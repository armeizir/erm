from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, Client
from django.urls import reverse
from . import test_completion as baseline
from .authorization_services import digest
from .history_services import frozen_groups, scoped_snapshots
from .models import RiskAppetiteSnapshot, RiskAppetiteStatement


class FinalFixture(TestCase):
    def setUp(self):
        baseline.SimulationSnapshotTests.setUp(self)
        self.snapshot = lambda: baseline.SimulationSnapshotTests.snapshot(self)

    def official(self, value=0):
        self.history.metric_value = value
        self.history.save()
        self.activate()
        return self.snapshot()


class HistoryFinalTests(FinalFixture):
    def test_policy_owner_boundary_and_code_drift_leave_history_frozen(self):
        snapshot = self.official()
        payload = deepcopy(snapshot.payload)
        other = Group.objects.create(name='Changed owner')
        with self.assertRaises(IntegrityError), transaction.atomic():
            RiskAppetiteStatement.objects.filter(pk=self.version.statement_id).update(
                code='Changed live code', owner=other)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.version.boundaries.update(value=999)
        self.version.policy = 'Changed in-memory policy'
        snapshot.refresh_from_db()
        self.assertEqual(snapshot.payload, payload)
        self.assertEqual(frozen_groups(snapshot)[0]['status'], 'NORMAL')
        self.assertTrue(scoped_snapshots(self.user).filter(pk=snapshot.pk).exists())
        response = self.client.get(reverse('raf-history'))
        self.assertContains(response, payload['statement']['code'])
        self.assertNotContains(response, 'Changed live code')
        self.assertEqual(self.client.get(reverse('raf-snapshot', args=[snapshot.pk])).status_code, 200)

    def test_export_digest_and_revoked_source_permission(self):
        snapshot = self.official()
        url = reverse('raf-snapshot', args=[snapshot.pk]) + '?export=json'
        response = self.client.get(url)
        self.assertEqual(response.json()['digest'], digest(response.json()['payload']))
        self.assertIn('no-store', response['Cache-Control'])
        self.user.user_permissions.remove(Permission.objects.get(
            content_type__app_label='corporate_risk', codename='view_riskmetric'))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(reverse('raf-history')).context['snapshots'], [])

    def test_tampered_payload_is_never_reclassified(self):
        snapshot = self.official()
        snapshot.payload['groups'][0]['rows'][0]['observed'] = '999'
        with self.assertRaises(ValidationError):
            frozen_groups(snapshot)

    def test_missing_and_partial_operands_never_normal(self):
        snapshot = self.official()
        for row in snapshot.payload['groups'][0]['rows']:
            row.pop('observed')
        snapshot.digest = digest(snapshot.payload)
        self.assertEqual(frozen_groups(snapshot)[0]['status'], 'NO DATA')
        snapshot.payload['groups'][0]['rows'][0]['observed'] = '0'
        snapshot.digest = digest(snapshot.payload)
        self.assertEqual(frozen_groups(snapshot)[0]['status'], 'INCOMPLETE')


class AlertTests(FinalFixture):
    def setUp(self):
        super().setUp()
        baseline.grant(self.user, 'view_riskappetitealert', 'add_riskappetitealert', 'manage_alert', 'close_alert')

    def detect(self, value=25):
        from .alert_services import detect_alerts
        return detect_alerts(self.user, self.official(value).pk)[0]

    def event(self, alert, action, sequence, user=None, **kwargs):
        from .alert_services import follow_up
        return follow_up(user or self.user, alert.pk, action=action, expected_sequence=sequence,
                         note='Synthetic follow-up', **kwargs)

    def test_detection_is_idempotent_and_uses_saved_boundary(self):
        from .alert_services import detect_alerts
        from .models import RiskAppetiteAlert
        alert = self.detect()
        self.assertEqual(alert.level, 'BREACH')
        self.history.metric_value = 0; self.history.save()
        self.assertEqual(detect_alerts(self.user, alert.snapshot_id)[0].pk, alert.pk)
        self.assertEqual(RiskAppetiteAlert.objects.count(), 1)
        self.assertEqual(alert.snapshot.payload['groups'][0]['status'], 'BREACH')

    def test_normal_has_no_alert_or_external_delivery(self):
        from .alert_services import detect_alerts
        from risk.ews_models import EWSAlert
        from django.core import mail
        with patch('risk.ews_services.send_approved') as delivery:
            self.assertEqual(detect_alerts(self.user, self.official().pk), [])
            delivery.assert_not_called()
        self.assertFalse(EWSAlert.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_warning_exact_appetite_and_strict_boundaries(self):
        alert = self.detect(15)
        self.assertEqual(alert.level, 'WARNING')

    def test_followup_pairing_separation_and_stale_submit(self):
        from .alert_services import alert_state
        from risk.models import PenugasanUnitBisnis
        alert = self.detect()
        self.event(alert, 'acknowledged', 0)
        with self.assertRaises(ValidationError):
            self.event(alert, 'working', 0)
        self.event(alert, 'working', 1)
        with self.assertRaises(ValidationError):
            self.event(alert, 'submitted', 2)
        self.event(alert, 'submitted', 2, evidence='Evidence A')
        with self.assertRaises(PermissionDenied):
            self.event(alert, 'closed', 3, evidence='Verification')
        pairing = self.users[1]
        baseline.grant(pairing, 'view_riskappetitesnapshot', 'view_riskappetitealert', 'close_alert')
        pairing.user_permissions.add(*Permission.objects.filter(content_type__app_label='corporate_risk',
            codename__in=['view_riskmetric', 'view_montecarlometrichistory']))
        pairing = User.objects.get(pk=pairing.pk)
        PenugasanUnitBisnis.objects.create(user=pairing, unit_bisnis=self.group, peran='PAIRING_OFFICER')
        self.event(alert, 'closed', 3, user=pairing, evidence='Independent verification')
        self.assertEqual(alert_state(alert)['state'], 'closed')
        self.assertEqual(alert.level, 'BREACH')
        self.event(alert, 'reopened', 4)
        self.assertEqual(alert_state(alert)['state'], 'reopened')

    def test_csrf_methods_permissions_and_forged_snapshot(self):
        alert = self.detect()
        url = reverse('raf-alerts')
        csrf = Client(enforce_csrf_checks=True); csrf.force_login(self.user)
        self.assertEqual(csrf.post(url, {'snapshot': alert.snapshot_id}).status_code, 403)
        self.assertEqual(self.client.put(url).status_code, 405)
        self.assertContains(self.client.get(url), 'BREACH')
        self.assertEqual(self.client.get(reverse('raf-alert', args=[alert.pk])).status_code, 200)
        self.assertEqual(self.client.post(url, {'snapshot': 'bad'}).status_code, 400)
        self.user.groups.clear()
        self.assertEqual(self.client.post(url, {'snapshot': alert.snapshot_id}).status_code, 404)
        self.assertEqual(self.client.get(reverse('raf-alert', args=[alert.pk])).status_code, 404)

    def test_immutable_alert_event_and_sql_sequence(self):
        from .models import RiskAppetiteAlert, RiskAppetiteAlertEvent
        alert = self.detect()
        event = self.event(alert, 'acknowledged', 0)
        for instance in (alert, event):
            with self.assertRaises(ValidationError): instance.delete()
            with self.assertRaises(ValidationError): instance.save()
        for table in ('riskappetitealert', 'riskappetitealertevent'):
            with self.assertRaises(IntegrityError), transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(f'DELETE FROM risk_appetite_{table}')
        with self.assertRaises(IntegrityError), transaction.atomic():
            RiskAppetiteAlertEvent.objects.create(alert=alert, sequence=3, action='closed', actor=self.user,
                                                  note='Bypass', evidence='Bypass')

    def test_rollback_refuses_alert_evidence(self):
        from importlib import import_module
        from django.apps import apps
        from types import SimpleNamespace
        self.detect()
        with self.assertRaises(RuntimeError):
            import_module('risk_appetite.migrations.0007_monitoring').remove(apps, SimpleNamespace(connection=connection))


class DashboardTests(FinalFixture):
    def test_dashboard_without_permission_is_forbidden(self):
        response = self.client.get(reverse('executive_risk_v2_dashboard'))
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, 'Gangguan Padam System', status_code=403)

    def test_no_risk_access_never_exposes_demo_workbook(self):
        self.user.user_permissions.add(Permission.objects.get(
            content_type__app_label='risk',
            codename='view_profilrisikokorporatitem'
        ))
        self.client.force_login(self.user)
        empty = self.mapping.risk.__class__.objects.none()
        with patch('risk.executive_risk_v2.get_accessible_corporate_risk_items',
                   return_value=empty):
            response = self.client.get(reverse('executive_risk_v2_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Belum ada data profil risiko korporat.')
        self.assertNotContains(response, 'Gangguan Padam System')
        self.assertIn('no-store', response['Cache-Control'])

    def test_exact_period_no_fallback_to_old_normal(self):
        from .dashboard_services import risk_summary
        snapshot = self.official()
        summary = risk_summary(self.user, self.mapping.risk, self.start)
        self.assertEqual(summary['status'], 'NORMAL')
        self.assertTrue(summary['complete'])
        self.assertEqual(risk_summary(self.user, self.mapping.risk, self.today)['status'], 'NO DATA')
        self.assertEqual(summary['rows'][0]['snapshot'].pk, snapshot.pk)

    def test_source_permissions_fail_closed(self):
        from .dashboard_services import risk_summary
        self.official(25)
        self.user.user_permissions.clear()
        self.user = User.objects.get(pk=self.user.pk)
        summary = risk_summary(self.user, self.mapping.risk, self.start)
        self.assertEqual(summary['status'], 'NO DATA')
        self.assertEqual(summary['rows'], [])
        baseline.grant(self.user, 'view_riskappetitesnapshot')
        self.assertEqual(risk_summary(self.user, self.mapping.risk, self.start)['status'], 'INCOMPLETE')

    def test_executive_panel_period_drilldown_and_cache(self):
        self.official(25)
        self.user.user_permissions.add(Permission.objects.get(content_type__app_label='risk', codename='view_profilrisikokorporatitem'))
        url = reverse('executive_risk_v2_dashboard')
        with patch('risk_appetite.dashboard_services.timezone.localdate', return_value=self.today):
            response = self.client.get(url, {'risk': self.mapping.risk_id, 'year': self.start.year,
                                            'raf_period': self.start.strftime('%Y-%m')})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Risk Appetite Framework')
        self.assertEqual(response.context['raf']['status'], 'BREACH')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(self.client.get(url, {'raf_period': 'not-a-month'}).status_code, 400)
        self.assertEqual(self.client.get(reverse('raf-dashboard'), {'period': 'bad'}).status_code, 400)

    def test_dashboard_read_only_and_no_implicit_alert(self):
        from .models import RiskAppetiteAlert
        self.official()
        with patch('risk_appetite.dashboard_services.timezone.localdate', return_value=self.today):
            response = self.client.get(reverse('raf-dashboard'), {'period': self.start.strftime('%Y-%m')})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(RiskAppetiteAlert.objects.exists())
        self.assertEqual(self.client.post(reverse('raf-dashboard')).status_code, 405)


class PredictiveTests(FinalFixture):
    def setUp(self):
        super().setUp()
        from .predictive_services import shift_month
        self.version.end = date(self.start.year+1, 12, 31)
        self.version.save(update_fields=['end'])
        baseline.grant(self.user, 'view_riskappetiteprediction', 'add_riskappetiteprediction')
        self.user.user_permissions.add(*Permission.objects.filter(
            codename__in=['view_riskforecastresult', 'view_multimetricmontecarloresult']))
        self.user = User.objects.get(pk=self.user.pk)
        self.horizon = shift_month(self.start, 1)

    def inputs(self, mode='stress', **kwargs):
        return dict(mapping_id=self.mapping.pk, source_kind='metric_actual', mode=mode,
            horizon=self.horizon, rationale='Synthetic isolated scenario', observed=25, trials=1000, seed=7, **kwargs)

    def histories(self, value=25):
        from corporate_risk.models import MonteCarloMetricHistory
        from masterdata.models import PeriodeLaporan
        from .predictive_services import shift_month
        from .mapping_services import period_end
        for offset in (-2, -1):
            start = shift_month(self.start, offset)
            period = PeriodeLaporan.objects.create(tahun_buku=self.period.tahun_buku,
                kode_periode=f'RAF-MC-{offset}', nama_periode=f'Synthetic {offset}', jenis_periode='bulanan',
                tanggal_mulai=start, tanggal_selesai=period_end(start))
            MonteCarloMetricHistory.objects.create(metric=self.metric, periode=period, tanggal_data=start,
                metric_value=value, status='verified')

    def test_stress_read_only_zero_and_frozen_policy(self):
        from .predictive_services import prediction
        from .models import RiskAppetitePrediction
        snapshot = self.official()
        data = self.inputs(); data['observed'] = 0
        before = list(self.version.boundaries.values())
        result = prediction(self.user, snapshot, **data)
        self.assertFalse(result['official'])
        self.assertEqual(result['rows'][0]['status'], 'NORMAL')
        self.assertIsNone(result['rows'][0]['rows'][0]['probability_breach_pct'])
        self.assertFalse(RiskAppetitePrediction.objects.exists())
        self.assertEqual(list(self.version.boundaries.values()), before)

    def test_nonfinite_missing_and_unbound_input_blocked(self):
        from .predictive_services import prediction
        snapshot = self.official()
        for value in (None, 'NaN', 'Infinity'):
            data = self.inputs(); data['observed'] = value
            with self.assertRaises(ValueError): prediction(self.user, snapshot, **data)
        data = self.inputs(); data['mapping_id'] = 999999
        with self.assertRaises(ValidationError): prediction(self.user, snapshot, **data)

    def test_forecast_exact_horizon_and_no_probability_inference(self):
        from risk.models import RiskForecastResult
        from .predictive_services import prediction
        from .mapping_services import period_end
        snapshot = self.official()
        source = RiskForecastResult.objects.create(risk_metric=self.metric, forecast_date=self.start,
            period_start=self.horizon, period_end=period_end(self.horizon), forecast_value=25, confidence_level='P50')
        result = prediction(self.user, snapshot, **self.inputs('forecast', forecast_id=source.pk))
        self.assertEqual(result['rows'][0]['status'], 'BREACH')
        self.assertIsNone(result['rows'][0]['rows'][0]['probability_breach_pct'])
        self.assertEqual(result['sources'][0]['id'], source.pk)
        source.period_end = source.period_end+timedelta(days=1); source.save()
        with self.assertRaises(ValidationError):
            prediction(self.user, snapshot, **self.inputs('forecast', forecast_id=source.pk))

    def test_saved_monte_carlo_uses_monthly_not_annual_totals(self):
        from corporate_risk.models import MultiMetricMonteCarloResult
        from .predictive_services import prediction
        snapshot = self.official()
        source = MultiMetricMonteCarloResult.objects.create(corporate_risk_item=self.mapping.risk,
            forecast_periode=self.period, baseline_value=99999, metric_snapshot={'metrics': [{
                'metric_id': self.metric.pk, 'unit': 'jam', 'direction': 'increase',
                'history_rows': [{'tanggal': self.start.isoformat(), 'actual': 0}],
                'projection_rows': [{'bulan_index': 1, 'p50': 15, 'p20': 12, 'p80': 19}]}]})
        result = prediction(self.user, snapshot, **self.inputs('saved_mc', result_id=source.pk))
        self.assertEqual(Decimal(result['rows'][0]['value']), 15)
        self.assertEqual(result['rows'][0]['status'], 'WARNING')
        self.assertIsNone(result['rows'][0]['rows'][0]['probability_breach_pct'])
        source.metric_snapshot['metrics'][0]['projection_rows'][0]['p50'] = None
        source.save()
        with self.assertRaises(ValueError):
            prediction(self.user, snapshot, **self.inputs('saved_mc', result_id=source.pk))

    def test_monte_carlo_reproducible_empirical_probability_and_lineage(self):
        from .predictive_services import prediction
        self.histories()
        snapshot = self.official(25)
        result = prediction(self.user, snapshot, **self.inputs('monte_carlo'))
        second = prediction(self.user, snapshot, **self.inputs('monte_carlo'))
        self.assertEqual(result['rows'], second['rows'])
        self.assertEqual(len(result['sources']), 3)
        row = result['rows'][0]
        self.assertEqual(row['status'], 'BREACH')
        by_kind = {r['kind']: r for r in row['rows']}
        self.assertEqual(Decimal(by_kind['Appetite']['probability_breach_pct']), 100)
        self.assertEqual(Decimal(by_kind['Capacity']['probability_breach_pct']), 0)
        self.assertEqual(row['rows'][0]['sample_count'], 1000)
        self.assertLessEqual(row['p05'], float(row['value']))
        self.assertGreaterEqual(row['p95'], float(row['value']))

    def test_monte_carlo_missing_unverified_and_drift_fail_closed(self):
        from corporate_risk.models import MonteCarloMetricHistory
        from .predictive_services import prediction
        snapshot = self.official(25)
        with self.assertRaises(ValidationError): prediction(self.user, snapshot, **self.inputs('monte_carlo'))
        self.histories()
        MonteCarloMetricHistory.objects.filter(metric=self.metric).exclude(pk=self.history.pk).update(status='updated')
        with self.assertRaises(ValidationError): prediction(self.user, snapshot, **self.inputs('monte_carlo'))
        MonteCarloMetricHistory.objects.filter(metric=self.metric).update(status='verified')
        self.history.metric_value=20; self.history.save()
        with self.assertRaises(ValidationError): prediction(self.user, snapshot, **self.inputs('monte_carlo'))

    def test_trials_horizon_and_unit_guard(self):
        from .predictive_services import prediction
        snapshot = self.official()
        for changes in ({'horizon': self.start}, {'trials': 1000000}, {'seed': -1}):
            data = self.inputs('monte_carlo'); data.update(changes)
            with self.assertRaises(ValidationError): prediction(self.user, snapshot, **data)
        self.metric.unit = 'MW'; self.metric.save()
        with self.assertRaises(ValidationError): prediction(self.user, snapshot, **self.inputs('forecast', forecast_id=1))

    def test_saved_prediction_is_immutable_after_source_change(self):
        from .predictive_services import save_prediction
        from .models import RiskAppetitePrediction
        snapshot = self.official()
        result = save_prediction(self.user, snapshot, **self.inputs())
        payload = deepcopy(result.payload)
        self.history.metric_value = 999; self.history.save()
        result.refresh_from_db()
        self.assertEqual(result.payload, payload)
        self.assertEqual(result.digest, digest(payload))
        with self.assertRaises(ValidationError): result.save()
        with self.assertRaises(ValidationError): RiskAppetitePrediction.objects.all().delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute('UPDATE risk_appetite_riskappetiteprediction SET digest=%s', ['tampered'])

    def test_prediction_http_csrf_permissions_export_and_no_notifications(self):
        from django.core import mail
        snapshot = self.official()
        url = reverse('raf-predictive', args=[snapshot.pk])
        data = self.inputs(); data['horizon'] = self.horizon.strftime('%Y-%m')
        self.assertContains(self.client.get(url), 'Predictive Risk Management')
        self.assertContains(self.client.post(url, data), 'BREACH')
        csrf = Client(enforce_csrf_checks=True); csrf.force_login(self.user)
        self.assertEqual(csrf.post(url, data).status_code, 403)
        response = self.client.post(url, {**data, 'save': '1'})
        self.assertEqual(response.status_code, 302)
        exported = self.client.get(response.url+'?export=json')
        self.assertEqual(exported.json()['digest'], digest(exported.json()['payload']))
        self.assertIn('no-store', exported['Cache-Control'])
        self.assertEqual(len(mail.outbox), 0)
        self.user.groups.clear()
        self.assertEqual(self.client.get(response.url).status_code, 404)

    def test_prediction_permission_and_source_permissions_are_separate(self):
        from .predictive_services import prediction
        snapshot = self.official()
        self.user.user_permissions.remove(Permission.objects.get(content_type__app_label='risk', codename='view_riskforecastresult'))
        self.user = User.objects.get(pk=self.user.pk)
        with self.assertRaises(PermissionDenied): prediction(self.user, snapshot, **self.inputs('forecast', forecast_id=1))
        baseline.grant(self.users[1], 'view_riskappetitesnapshot')
        with self.assertRaises(PermissionDenied): prediction(self.users[1], snapshot, **self.inputs())

    def test_predictive_rollback_refuses_saved_evidence(self):
        from importlib import import_module
        from django.apps import apps
        from types import SimpleNamespace
        from .predictive_services import save_prediction
        save_prediction(self.user, self.official(), **self.inputs())
        with self.assertRaises(RuntimeError):
            import_module('risk_appetite.migrations.0008_predictive_evidence').remove(apps, SimpleNamespace(connection=connection))

    def test_readiness_is_read_only_with_saved_evidence(self):
        from io import StringIO
        import json
        from django.core.management import call_command
        from .predictive_services import save_prediction
        from .models import RiskAppetitePrediction
        saved = save_prediction(self.user, self.official(), **self.inputs())
        out = StringIO()
        call_command('raf_readiness', strict=True, stdout=out)
        report = json.loads(out.getvalue())
        self.assertTrue(report['technical_ready'])
        self.assertEqual(report['business_evidence_counts']['predictions'], 1)
        self.assertEqual(RiskAppetitePrediction.objects.get().digest, saved.digest)

    def test_executive_summary_exposes_saved_predictive_separately_from_actual(self):
        from .predictive_services import save_prediction
        from .dashboard_services import risk_summary
        saved = save_prediction(self.user, self.official(), **self.inputs())
        summary = risk_summary(self.user, self.mapping.risk, self.start)
        self.assertEqual(summary['status'], 'NORMAL')
        self.assertEqual(summary['rows'][0]['predictive'].pk, saved.pk)
        self.assertEqual(summary['rows'][0]['predictive'].payload['rows'][0]['status'], 'BREACH')
        self.user.user_permissions.remove(Permission.objects.get(content_type__app_label='risk_appetite', codename='view_riskappetiteprediction'))
        self.user = User.objects.get(pk=self.user.pk)
        self.assertIsNone(risk_summary(self.user, self.mapping.risk, self.start)['rows'][0]['predictive'])

    def test_saved_prediction_permission_revocation_and_xss(self):
        from .predictive_services import save_prediction
        data = self.inputs(); data['rationale'] = '<script>alert(1)</script>'
        saved = save_prediction(self.user, self.official(), **data)
        url = reverse('raf-prediction', args=[saved.pk])
        self.assertContains(self.client.get(url), '&lt;script&gt;')
        self.assertNotContains(self.client.get(url), '<script>alert(1)</script>')
        self.user.user_permissions.remove(Permission.objects.get(content_type__app_label='corporate_risk', codename='view_montecarlometrichistory'))
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_downward_boundary_probability_uses_operator_at_equality(self):
        from types import SimpleNamespace
        from .predictive_services import compare_projection
        bounds = [SimpleNamespace(id=i, kind=k, value=v, direction='Turun', operator='>=')
            for i, (k, v) in enumerate(zip(('Appetite', 'Tolerance', 'Limit', 'Capacity'), (40, 30, 20, 10)))]
        result = compare_projection(bounds, 40, [40, 39, 41, 40])
        self.assertEqual(result['status'], 'NORMAL')
        self.assertEqual(result['rows'][0]['probability_breach_pct'], Decimal(25))
        bounds[0].operator = '>'
        result = compare_projection(bounds, 40, [40, 39, 41, 40])
        self.assertEqual(result['status'], 'WARNING')
        self.assertEqual(result['rows'][0]['probability_breach_pct'], Decimal(75))
