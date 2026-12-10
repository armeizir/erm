from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, IntegrityError, transaction
from django.test import Client, TestCase, SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from masterdata.models import OrganizationUnit, OrganizationUnitAccessGroup
from smt.models import Document
from . import tests as phase1
from . import test_evaluation_3a as phase3
from .models import RiskAppetiteAuthorization as Authorization, RiskAppetiteAuthorizationEvent as Event
from .models import RiskAppetiteSnapshot as Snapshot, RiskAppetiteBinding, RiskAppetiteVersion
from .authorization_services import (request_authorization, decide_authorization, authorization_valid,
    policy_authorization, cross_unit_authorization, digest)
from .workspace_services import consistency_errors, what_if, create_snapshot, version_preview


def grant(user, *names):
    user.user_permissions.add(*Permission.objects.filter(content_type__app_label='risk_appetite', codename__in=names))
    for attr in ('_perm_cache', '_user_perm_cache', '_group_perm_cache'):
        user.__dict__.pop(attr, None)


class AuthorizationTests(TestCase):
    def setUp(self):
        phase1.PolicyWorkflowTests.setUp(self)
        self.version = phase1.PolicyWorkflowTests.create(self)
        self.today = timezone.localdate()
        self.end = self.today + timedelta(days=10)
        self.doc = Document.objects.get(pk=self.data['document'])
        Document.objects.filter(pk=self.doc.pk).update(status='active', tanggal_berlaku=self.today)
        self.doc.refresh_from_db()
        for user in self.users:
            grant(user, 'view_riskappetiteauthorization', 'add_riskappetiteauthorization',
                  'approve_authorization', 'approve_corporate_authorization', 'revoke_authorization')
        self.args = dict(kind='corporate_policy', owner=self.group, document=self.doc,
                         start=self.today, end=self.end, evidence='Keputusan UAT hlm. 2', rationale='Fixture uji terisolasi')

    def request(self, **kwargs):
        return request_authorization(self.users[0], **(self.args | kwargs))

    def approved(self):
        auth = self.request()
        decide_authorization(self.users[1], auth.pk, 'OwnerApproved', 'Keputusan reviewer')
        return auth

    def test_request_approve_revoke_lifecycle(self):
        auth = self.request()
        self.assertFalse(authorization_valid(auth, self.today, self.end))
        decide_authorization(self.users[1], auth.pk, 'OwnerApproved', 'Persetujuan tertulis')
        self.assertTrue(authorization_valid(auth, self.today, self.end))
        decide_authorization(self.users[2], auth.pk, 'Revoked', 'Pencabutan tertulis')
        self.assertFalse(authorization_valid(auth, self.today, self.end))
        self.assertEqual(list(auth.events.values_list('action', flat=True)), ['Requested', 'OwnerApproved', 'Revoked'])

    def test_corporate_scope_requires_distinct_authority_permission(self):
        auth = self.request()
        self.users[1].user_permissions.remove(Permission.objects.get(content_type__app_label='risk_appetite',codename='approve_corporate_authorization'))
        user=User.objects.get(pk=self.users[1].pk)
        with self.assertRaises(PermissionDenied):
            decide_authorization(user,auth.pk,'OwnerApproved','Not corporate authority')

    def test_corporate_authority_must_belong_to_document_unit(self):
        auth=self.request()
        self.users[1].groups.clear()
        with self.assertRaises(PermissionDenied):
            decide_authorization(self.users[1],auth.pk,'OwnerApproved','Wrong unit')

    def test_requester_cannot_approve_even_superuser(self):
        auth = self.request()
        self.users[0].is_superuser = True
        with self.assertRaises(PermissionDenied):
            decide_authorization(self.users[0], auth.pk, 'OwnerApproved', 'Tidak sah')
        self.assertEqual(auth.events.count(), 1)

    def test_permissions_active_staff_and_scope(self):
        for field in ('is_staff', 'is_active'):
            user = User.objects.get(pk=self.users[1].pk)
            setattr(user, field, False)
            with self.assertRaises(PermissionDenied):
                request_authorization(user, **self.args)
        outsider = User.objects.create_user('outsider', is_staff=True)
        grant(outsider, 'add_riskappetiteauthorization', 'approve_authorization')
        with self.assertRaises(PermissionDenied):
            request_authorization(outsider, **self.args)
        auth = self.request()
        with self.assertRaises(PermissionDenied):
            decide_authorization(outsider, auth.pk, 'OwnerApproved', 'Tidak sah')

    def test_dates_evidence_and_document_required(self):
        for changes in ({'end': self.today-timedelta(days=1)}, {'evidence': ' '}, {'rationale': ' '}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.request(**changes)
        Document.objects.filter(pk=self.doc.pk).update(tanggal_berlaku=None)
        with self.assertRaises(ValidationError):
            self.request()
        self.assertFalse(Authorization.objects.exists())

    def test_document_drift_and_expiry_fail_closed(self):
        auth = self.approved()
        self.assertFalse(authorization_valid(auth, self.today-timedelta(days=1), self.end))
        self.assertFalse(authorization_valid(auth, self.today, self.end+timedelta(days=1)))
        Document.objects.filter(pk=self.doc.pk).update(ruang_lingkup='Berubah')
        self.assertFalse(authorization_valid(auth, self.today, self.end))

    def test_pending_document_drift_cannot_be_approved(self):
        auth = self.request()
        Document.objects.filter(pk=self.doc.pk).update(revisi='99')
        with self.assertRaises(ValidationError):
            decide_authorization(self.users[1], auth.pk, 'OwnerApproved', 'Tidak sah')
        self.assertEqual(auth.events.count(), 1)

    def test_duplicate_revoked_and_wrong_action_rejected(self):
        auth = self.approved()
        for action in ('OwnerApproved', 'ProviderApproved', 'Effective'):
            with self.subTest(action=action), self.assertRaises(ValidationError):
                decide_authorization(self.users[2], auth.pk, action, 'Duplikat')
        decide_authorization(self.users[2], auth.pk, 'Revoked', 'Cabut')
        with self.assertRaises(ValidationError):
            decide_authorization(self.users[1], auth.pk, 'OwnerApproved', 'Ulang')

    def test_immutable_orm_and_sql_and_sod_database_guard(self):
        auth = self.request()
        with self.assertRaises(ValidationError):
            Authorization.objects.filter(pk=auth.pk).update(evidence='Changed')
        with self.assertRaises(ValidationError):
            auth.delete()
        with self.assertRaises(ValidationError):
            auth.save()
        for table in ('risk_appetite_riskappetiteauthorization', 'risk_appetite_riskappetiteauthorizationevent'):
            for sql in (f'UPDATE {table} SET evidence=%s', f'DELETE FROM {table} WHERE evidence != %s'):
                with self.subTest(sql=sql), self.assertRaises(IntegrityError), transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(sql, ['Changed'])
        with self.assertRaises(IntegrityError), transaction.atomic():
            Event.objects.create(authorization=auth, actor=self.users[0], action='OwnerApproved', evidence='x', snapshot={})

    def test_register_scope_csrf_and_safe_rendering(self):
        auth = self.request(evidence='<script>alert(1)</script>')
        url = reverse('raf-authorizations')
        response = self.client.get(url)
        self.assertContains(response, '&lt;script&gt;alert(1)&lt;/script&gt;')
        self.assertIn('no-store', response['Cache-Control'])
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.users[1])
        self.assertEqual(csrf.post(reverse('raf-authorization-action', args=[auth.pk]), {'action':'OwnerApproved','evidence':'x'}).status_code, 403)
        self.users[0].groups.clear()
        self.assertNotContains(self.client.get(url), '&lt;script&gt;')
        self.assertEqual(self.client.post(reverse('raf-authorization-action',args=[auth.pk]), {'action':'Revoked','evidence':'x'}).status_code, 404)

    def test_ui_creates_request_and_records_decision(self):
        data = {k: (v.pk if hasattr(v, 'pk') else v) for k,v in self.args.items()}
        self.assertEqual(self.client.post(reverse('raf-authorizations'), data).status_code, 302)
        auth = Authorization.objects.get()
        self.client.force_login(self.users[1])
        url = reverse('raf-authorization-action', args=[auth.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, {'action':'OwnerApproved','evidence':'Keputusan'}).status_code, 302)
        self.assertTrue(authorization_valid(auth,self.today,self.end))

    def cross_source(self):
        from monthly_report.tests import MonthlyRiskReportAdminTests
        from risk.models import KontrakManajemen, ReAssessmentSummary, ProfilRisikoKorporatSumber
        provider = Group.objects.create(name='Provider RAF')
        org = OrganizationUnit.objects.create(code='PROVIDER', name='Provider RAF')
        OrganizationUnitAccessGroup.objects.create(group=provider, organization_unit=org)
        km = KontrakManajemen.objects.create(judul='KM RAF', tahun=self.today.year, unit_bisnis=provider)
        summary = ReAssessmentSummary.objects.create(judul='Sumber RAF', tahun=self.today.year, unit_bisnis=provider, kontrak_manajemen=km)
        item = MonthlyRiskReportAdminTests._risk_item(self, SimpleNamespace(pk=summary.pk,reassessment=summary))
        item.unit_bisnis = provider
        item.key_risk_indicators = 'Durasi'; item.unit_satuan_kri = 'jam'; item.kri_threshold_direction='lower_better'
        item.valid_from=None; item.valid_to=None; item.save()
        source = ProfilRisikoKorporatSumber.objects.create(risiko_korporat=self.version.mappings.get().risk,reassessment_item=item)
        self.users[2].groups.set([provider])
        return provider, source

    def test_cross_unit_requires_both_independent_scoped_approvers(self):
        provider, source = self.cross_source()
        auth = self.request(kind='cross_unit', provider=provider, source=source)
        with self.assertRaises(PermissionDenied):
            decide_authorization(self.users[1], auth.pk, 'ProviderApproved', 'Wrong unit')
        decide_authorization(self.users[1], auth.pk, 'OwnerApproved', 'Owner approval')
        self.assertFalse(authorization_valid(auth, self.today, self.end))
        decide_authorization(self.users[2], auth.pk, 'ProviderApproved', 'Provider approval')
        self.assertTrue(authorization_valid(auth, self.today, self.end))
        self.assertEqual(cross_unit_authorization(self.version, source, self.today, self.end), auth)
        self.assertFalse(self.users[1].has_perm('monthly_report.view_monthlyriskreport'))

    def test_cross_unit_binding_and_revocation(self):
        from .binding_services import validate_binding
        provider, source = self.cross_source()
        mapping = self.version.mappings.get(); mapping.kri=source; mapping.save()
        binding = RiskAppetiteBinding(boundary=self.version.boundaries.first(), mapping=mapping,
                                       source_kind='mrr_kri', rationale='Explicit')
        with self.assertRaises(ValidationError):
            validate_binding(binding)
        auth = self.request(kind='cross_unit', provider=provider, source=source)
        decide_authorization(self.users[1],auth.pk,'OwnerApproved','Owner')
        decide_authorization(self.users[2],auth.pk,'ProviderApproved','Provider')
        validate_binding(binding)
        decide_authorization(self.users[1],auth.pk,'Revoked','Revoked')
        with self.assertRaises(ValidationError):
            validate_binding(binding)

    def test_corporate_document_grant_and_editor_integration(self):
        other = OrganizationUnit.objects.create(code='CORPORATE',name='Corporate')
        Document.objects.filter(pk=self.doc.pk).update(unit_pemilik=other)
        self.doc.refresh_from_db()
        self.users[0].user_permissions.add(Permission.objects.get(content_type__app_label='smt', codename='view_document'))
        for attr in ('_perm_cache', '_user_perm_cache'): self.users[0].__dict__.pop(attr,None)
        corporate_group=Group.objects.create(name='Corporate authority')
        OrganizationUnitAccessGroup.objects.create(group=corporate_group,organization_unit=other)
        self.users[1].groups.add(corporate_group)
        with self.assertRaises(ValidationError):
            policy_authorization(self.version,self.today,self.today)
        auth = self.approved()
        self.assertEqual(policy_authorization(self.version,self.today,self.today), auth)
        self.client.force_login(self.users[0])
        response = self.client.get(reverse('raf-detail',args=[self.version.pk]))
        self.assertIn(self.doc, response.context['form'].fields['document'].queryset)
        decide_authorization(self.users[1],auth.pk,'Revoked','Revoked')
        self.assertEqual(self.client.post(reverse('raf-action',args=[self.version.pk,'Review'])).status_code,400)

    def test_cross_unit_source_retarget_or_definition_drift_revokes_validity(self):
        provider, source = self.cross_source()
        auth = self.request(kind='cross_unit', provider=provider, source=source)
        decide_authorization(self.users[1],auth.pk,'OwnerApproved','Owner')
        decide_authorization(self.users[2],auth.pk,'ProviderApproved','Provider')
        self.assertTrue(authorization_valid(auth,self.today,self.end))
        type(source.reassessment_item).objects.filter(pk=source.reassessment_item_id).update(key_risk_indicators='Changed definition')
        self.assertFalse(authorization_valid(auth,self.today,self.end))

    def test_rollback_refuses_authorization_evidence(self):
        from django.apps import apps
        from importlib import import_module
        self.request()
        remove = import_module('risk_appetite.migrations.0005_immutable_evidence_guards').remove
        with self.assertRaises(RuntimeError):
            remove(apps, SimpleNamespace(connection=connection))

    def test_no_historical_approval_inference(self):
        auth = self.request()
        with patch('risk_appetite.authorization_services.timezone.now', return_value=timezone.now()+timedelta(days=5)):
            decide_authorization(self.users[1],auth.pk,'OwnerApproved','Late approval')
        self.assertTrue(authorization_valid(auth,self.today,self.end))
        self.assertFalse(authorization_valid(auth,self.today,self.today+timedelta(days=3),historical=True))


class BoundaryConsistencyTests(SimpleTestCase):
    def boundaries(self, direction='Naik', values=(10,20,30,40)):
        return [SimpleNamespace(kind=k,value=v,unit='jam',horizon='Bulanan',measure='Operasional',
                 direction=direction,operator='<=' if direction=='Naik' else '>=')
                for k,v in zip(('Appetite','Tolerance','Limit','Capacity'),values)]

    def test_both_directions_and_equal_thresholds(self):
        self.assertEqual(consistency_errors(self.boundaries()), [])
        self.assertEqual(consistency_errors(self.boundaries('Turun',(40,30,20,10))), [])
        self.assertEqual(consistency_errors(self.boundaries(values=(0,0,0,0))), [])

    def test_inverted_missing_duplicate_and_nonfinite_rejected(self):
        for rows in (self.boundaries(values=(20,10,30,40)), self.boundaries()[:3],
                     self.boundaries()+self.boundaries()[:1], self.boundaries(values=(10,20,30,'NaN'))):
            self.assertTrue(consistency_errors(rows))

    def test_inconsistent_units_and_equal_strict_operator_rejected(self):
        rows=self.boundaries(); rows[0].unit='MW'
        self.assertTrue(consistency_errors(rows))
        rows=self.boundaries(values=(0,0,0,0)); rows[1].operator='<'
        self.assertTrue(consistency_errors(rows))


class SimulationSnapshotTests(TestCase):
    def setUp(self):
        phase3.EvaluationWorkspaceTests.setUp(self)
        self.bind = lambda: phase3.EvaluationWorkspaceTests.bind(self)
        self.activate = lambda: phase3.EvaluationWorkspaceTests.activate(self)
        Document.objects.filter(pk=self.version.document_id).update(status='active', tanggal_berlaku=self.start)
        self.bind()
        from risk.models import TaksonomiT3, ProfilRisikoKorporatItem
        taxonomy = TaksonomiT3.objects.create(kode='RAF-UAT', nama='Fixture UAT')
        ProfilRisikoKorporatItem.objects.filter(pk=self.mapping.risk_id).update(
            kategori_risiko_id=self.version.category_id, taksonomi_t3=taxonomy)
        grant(self.user, 'view_riskappetitesnapshot','add_riskappetitesnapshot')

    def snapshot(self):
        with patch('risk_appetite.workspace_services.timezone.localdate',return_value=self.today):
            return create_snapshot(self.user,self.version.pk,self.start)

    def test_simulation_does_not_mutate_official_data(self):
        before = list(self.version.boundaries.values())
        events = self.version.events.count()
        result = what_if(self.user,self.version,self.mapping.pk,'metric_actual',35,{'Capacity':50},self.start,self.end)
        self.assertTrue(result['hypothetical']); self.assertEqual(result['status'],'BREACH')
        self.assertEqual(list(self.version.boundaries.values()),before)
        self.assertEqual(self.version.events.count(),events)
        self.assertFalse(Snapshot.objects.exists())
        self.history.refresh_from_db(); self.assertEqual(self.history.metric_value,Decimal(0))

    def test_readiness_preview_for_draft_and_missing_data(self):
        preview=version_preview(self.user,self.version,self.start,self.end)
        self.assertTrue(preview['ready'])
        self.history.status='updated'; self.history.save()
        self.assertFalse(version_preview(self.user,self.version,self.start,self.end)['ready'])

    def test_invalid_what_if_and_outside_scope(self):
        with self.assertRaises(ValidationError):
            what_if(self.user,self.version,self.mapping.pk,'metric_actual',10,{'Appetite':100},self.start,self.end)
        with self.assertRaises(ValueError):
            what_if(self.user,self.version,self.mapping.pk,'metric_actual','NaN',{},self.start,self.end)
        self.user.groups.clear()
        with self.assertRaises(PermissionDenied):
            what_if(self.user,self.version,self.mapping.pk,'metric_actual',1,{},self.start,self.end)

    def test_simulation_ui_and_csrf(self):
        url=reverse('raf-simulation-version',args=[self.version.pk])+'?period='+self.start.strftime('%Y-%m')
        self.assertContains(self.client.get(url),'SIMULASI')
        self.assertEqual(self.client.get(reverse('raf-simulation')).status_code,200)
        data=dict(mapping=self.mapping.pk,source_kind='metric_actual',observed=25,evidence='Skenario UAT')
        self.assertContains(self.client.post(url,data),'Hasil hipotetis: BREACH')
        csrf=Client(enforce_csrf_checks=True); csrf.force_login(self.user)
        self.assertEqual(csrf.post(url,data).status_code,403)
        self.assertFalse(Snapshot.objects.exists())

    def test_snapshot_requires_effective_closed_period_and_source_access(self):
        with self.assertRaises(ValidationError): self.snapshot()
        self.activate()
        with self.assertRaises(ValidationError): create_snapshot(self.user,self.version.pk,self.start)
        self.user.user_permissions.remove(Permission.objects.get(content_type__app_label='corporate_risk',codename='view_montecarlometrichistory'))
        self.user=User.objects.get(pk=self.user.pk)
        with self.assertRaises(ValidationError): self.snapshot()
        self.assertFalse(Snapshot.objects.exists())

    def test_snapshot_captures_lineage_and_never_changes_with_source(self):
        self.activate(); snapshot=self.snapshot()
        payload=snapshot.payload
        self.assertEqual(payload['policy']['number'],1)
        self.assertEqual(len(payload['boundaries']),4)
        row=payload['groups'][0]['rows'][0]
        self.assertEqual(row['lineage']['id'],self.history.pk)
        self.assertEqual(row['lineage']['status'],'verified')
        self.assertEqual(Decimal(row['observed']),0)
        self.history.metric_value=999; self.history.save()
        snapshot.refresh_from_db()
        self.assertEqual(snapshot.payload,payload)
        self.assertEqual(snapshot.digest,digest(payload))
        with self.assertRaises(ValidationError): self.snapshot()
        self.assertEqual(Snapshot.objects.count(),1)

    def test_snapshot_immutable_at_orm_and_sql_layers(self):
        self.activate(); snapshot=self.snapshot()
        with self.assertRaises(ValidationError): snapshot.save()
        with self.assertRaises(ValidationError): Snapshot.objects.all().delete()
        for sql in ('UPDATE risk_appetite_riskappetitesnapshot SET digest=%s',
                    'DELETE FROM risk_appetite_riskappetitesnapshot WHERE digest!=%s'):
            with self.assertRaises(IntegrityError),transaction.atomic():
                with connection.cursor() as cursor: cursor.execute(sql,['tampered'])

    def test_snapshot_invalid_boundaries_or_missing_verified_data_rejected(self):
        self.activate()
        self.history.status='updated'; self.history.save()
        with self.assertRaises(ValidationError): self.snapshot()
        self.assertFalse(Snapshot.objects.exists())

    def test_snapshot_document_without_effective_date_rejected(self):
        self.activate()
        Document.objects.filter(pk=self.version.document_id).update(tanggal_berlaku=None)
        with self.assertRaises(ValidationError): self.snapshot()

    def test_snapshot_ui_history_permissions_and_scope(self):
        self.activate()
        with patch('risk_appetite.workspace_services.timezone.localdate',return_value=self.today):
            response=self.client.post(reverse('raf-history'),dict(version=self.version.pk,period=self.start.strftime('%Y-%m')))
        self.assertEqual(response.status_code,302)
        snapshot=Snapshot.objects.get()
        url=reverse('raf-snapshot',args=[snapshot.pk])
        self.assertContains(self.client.get(url),'Integritas: Valid')
        self.assertContains(self.client.get(reverse('raf-history')),self.version.statement.code)
        self.user.user_permissions.remove(Permission.objects.get(content_type__app_label='corporate_risk',codename='view_riskmetric'))
        self.assertEqual(self.client.get(url).status_code,403)
        self.user.groups.clear()
        self.assertEqual(self.client.get(url).status_code,404)

    def test_snapshot_forged_version_invalid_period_and_methods(self):
        url=reverse('raf-history')
        for period in ('','2026-99','9999-12'):
            self.assertEqual(self.client.post(url,dict(version=self.version.pk,period=period)).status_code,400)
        self.assertEqual(self.client.post(url,dict(version='not-id',period=self.start.strftime('%Y-%m'))).status_code,400)
        self.assertEqual(self.client.put(url).status_code,405)
        self.assertEqual(self.client.get(reverse('raf-simulation')+'?period=oops').status_code,400)

    def test_snapshot_permission_not_implied_by_policy_approval(self):
        grant(self.users[1], 'view_riskappetitesnapshot')
        with self.assertRaises(PermissionDenied):
            create_snapshot(self.users[1],self.version.pk,self.start)

    def test_snapshot_taxonomy_missing_blocks_official_evaluation(self):
        from risk.models import ProfilRisikoKorporatItem
        self.activate()
        ProfilRisikoKorporatItem.objects.filter(pk=self.mapping.risk_id).update(taksonomi_t3=None)
        with self.assertRaises(ValidationError): self.snapshot()

    def test_document_drift_after_policy_approval_blocks_snapshot(self):
        self.activate()
        Document.objects.filter(pk=self.version.document_id).update(ruang_lingkup='Changed after approval')
        with self.assertRaises(ValidationError): self.snapshot()

    def test_rollback_refuses_saved_snapshots(self):
        from django.apps import apps
        from importlib import import_module
        self.activate(); self.snapshot()
        remove = import_module('risk_appetite.migrations.0005_immutable_evidence_guards').remove
        with self.assertRaises(RuntimeError):
            remove(apps, SimpleNamespace(connection=connection))

    def test_concurrent_snapshot_conflict_is_retryable_without_partial_save(self):
        with patch('risk_appetite.workspace_views.create_snapshot',side_effect=IntegrityError('Concurrent writer')):
            response=self.client.post(reverse('raf-history'), dict(version=self.version.pk, period=self.start.strftime('%Y-%m')))
        self.assertEqual(response.status_code,409)
        self.assertFalse(Snapshot.objects.exists())

    def test_mrr_snapshot_captures_exact_approved_revision_and_lineage(self):
        from monthly_report.tests import MonthlyRiskReportAdminTests
        from monthly_report.models import MonthlyRiskReport, MonthlyRiskReportItem
        from risk.models import KontrakManajemen, ReAssessmentSummary, ProfilRisikoKorporatSumber
        RiskAppetiteBinding.objects.filter(boundary__version=self.version).delete()
        km=KontrakManajemen.objects.create(judul='KM snapshot',tahun=self.start.year,unit_bisnis=self.group)
        summary=ReAssessmentSummary.objects.create(judul='Profil snapshot',tahun=self.start.year,
                                                   unit_bisnis=self.group,kontrak_manajemen=km)
        event=MonthlyRiskReportAdminTests._risk_item(self,SimpleNamespace(pk=summary.pk,reassessment=summary))
        event.key_risk_indicators='Durasi gangguan'; event.unit_satuan_kri='jam'
        event.kri_threshold_direction='lower_better'; event.valid_from=None; event.valid_to=None; event.save()
        source=ProfilRisikoKorporatSumber.objects.create(risiko_korporat=self.mapping.risk,reassessment_item=event)
        self.mapping.metric=None; self.mapping.kri=source; self.mapping.save()
        for boundary in self.version.boundaries.all():
            RiskAppetiteBinding.objects.create(boundary=boundary,mapping=self.mapping,source_kind='mrr_kri',rationale='Fixture approved MRR')
        report=MonthlyRiskReport.objects.create(tahun_buku=self.period.tahun_buku,periode=self.period,
                                               reassessment=summary,prepared_by=self.user,versi=1)
        item=MonthlyRiskReportItem.objects.create(report=report,risk_event=event)
        MonthlyRiskReportItem.objects.filter(pk=item.pk).update(realisasi_nilai_kri=0)
        MonthlyRiskReport.objects.filter(pk=report.pk).update(status='approved')
        self.user.user_permissions.add(*Permission.objects.filter(content_type__app_label='monthly_report',
            codename__in=['view_monthlyriskreport','view_monthlyriskreportitem']))
        self.user=User.objects.get(pk=self.user.pk)
        self.activate()
        snapshot=self.snapshot()
        group=snapshot.payload['groups'][0]; row=group['rows'][0]
        self.assertEqual(group['source_kind'],'mrr_kri')
        self.assertEqual(group['status'],'NORMAL')
        self.assertEqual(row['lineage']['reassessment_id'],summary.pk)
        self.assertEqual(row['lineage']['report_id'],report.pk)
        self.assertEqual(row['lineage']['report_version'],1)
        self.assertEqual(row['lineage']['report_status'],'approved')
        self.assertEqual(row['lineage']['id'],item.pk)
        self.assertEqual(row['lineage']['source_id'],source.pk)
        self.assertEqual(Decimal(row['observed']),0)
        self.assertContains(self.client.get(reverse('raf-snapshot',args=[snapshot.pk])),'Integritas: Valid')
