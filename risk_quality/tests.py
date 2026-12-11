from datetime import date, datetime, timezone as dtz
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from django.contrib.admin import AdminSite
from django.core.exceptions import PermissionDenied
from django.core.management import call_command, CommandError
from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase
from .services import Audit, blank, numeric_findings
from .views import audit_view


def codes(row):
    return {x[0] for x in numeric_findings(row, 'd', 'p', 'e')}


class MeasurementTests(SimpleTestCase):
    def test_zero_is_not_missing(self):
        self.assertFalse(blank(0))
        self.assertEqual(codes(dict(d=0, p=0, e=0)), set())

    def test_percentage_is_divided_by_100(self):
        self.assertEqual(codes(dict(d=1000000, p=25, e=250000)), set())
        self.assertIn('exposure_mismatch', codes(dict(d=1000000, p=25, e=25000000)))

    def test_probability_range(self):
        for p in [-1, 101]:
            self.assertIn('probability_range', codes(dict(d=100, p=p, e=1)))

    def test_incomplete_and_missing_exposure(self):
        self.assertIn('measurement_incomplete', codes(dict(d=100, p=None, e=None)))
        self.assertIn('exposure_missing', codes(dict(d=100, p=20, e=None)))

    def test_rounding_tolerance(self):
        self.assertNotIn('exposure_mismatch', codes(dict(d=Decimal('100.01'), p=Decimal('33.33'), e=Decimal('33.33'))))

    def test_non_finite_rejected(self):
        for value in ['NaN', 'Infinity', 'bad']:
            self.assertIn('measurement_invalid', codes(dict(d=value, p=20, e=1)))

    def test_negative_values_reviewed(self):
        self.assertIn('negative_impact', codes(dict(d=-1, p=20, e=-1)))
        self.assertIn('negative_exposure', codes(dict(d=1, p=20, e=-1)))

    def test_blank_richtext(self):
        for value in [None, '', '  ', '<p><br></p>', '<p>&nbsp;</p>', '\xa0']:
            self.assertTrue(blank(value))
        self.assertFalse(blank('<p>Kontrol</p>'))

    def test_no_ordinal_score_fields_are_read(self):
        self.assertEqual(codes(dict(skor=25, dampak=5, kemungkinan=5)), set())


class AuditTests(SimpleTestCase):
    def model(self):
        return SimpleNamespace(_meta=SimpleNamespace(label='risk.Test'))

    def test_sample_cap_keeps_total(self):
        a=Audit(sample_limit=2)
        for i in range(10):
            a.add('risk.Test',i,'missing','field','Review')
        self.assertEqual(a.counts['missing'],10)
        self.assertEqual(len(a.samples),2)

    def test_missing_model_is_not_safe(self):
        a=Audit()
        with patch('risk_quality.services.apps.get_model',side_effect=LookupError):
            report=a.run()
        self.assertEqual(report['status'],'incomplete')
        self.assertEqual(report['total_findings'],0)

    def test_schema_mismatch_is_reported(self):
        a=Audit()
        model=SimpleNamespace(_meta=SimpleNamespace(concrete_fields=[]))
        with patch.object(a,'model',return_value=model):
            a.rows('risk.Test',['missing'],lambda m,r:None)
        self.assertEqual(a.coverage[0]['status'],'unsupported')

    def test_unknown_risk_type_does_not_force_numeric_formula(self):
        a=Audit()
        row=dict(pk=1,peristiwa_risiko='R',penyebab_risiko='C',existing_control='X',km_item=1,unit_bisnis=1,
                 jenis_risiko=None,key_risk_indicators='K',unit_satuan_kri='hari',threshold_aman='1',
                 threshold_hati_hati='2',threshold_bahaya='3',kri_threshold_direction='lower_better')
        def rows(label,keys,cb,active=False):
            if 'peristiwa_risiko' in keys: cb(self.model(),row)
        with patch.object(a,'rows',side_effect=rows):a.unit()
        self.assertEqual(a.counts['risk_type_missing'],1)
        self.assertEqual(a.counts['exposure_mismatch'],0)

    def test_kri_missing_is_a_finding(self):
        a=Audit();a.kri(self.model(),dict(pk=1,key_risk_indicators=None))
        self.assertEqual(a.counts['kri_missing'],1)

    def test_qualitative_no_numeric_requirement(self):
        a=Audit()
        def rows(label,keys,cb,active=False):
            if 'jenis_risiko' in keys and 'peristiwa_risiko' not in keys:
                cb(self.model(),dict(pk=1,jenis_risiko='kualitatif',**{k:None for k in keys if k!='jenis_risiko'}))
        with patch.object(a,'rows',side_effect=rows):a.unit()
        self.assertFalse(a.counts)

    def ews_report(self, due, state='sent', closed=False, reviewer=2):
        a=Audit(as_of=date(2026,11,27))
        def rows(label, keys, cb, active=False):
            if label.endswith('EWSAlert'):
                cb(self.model(),dict(pk=1,state=state,followup_state='closed' if closed else 'working',
                    due_date=due,reviewed_by=reviewer,reviewed_at=datetime(2026,11,1,tzinfo=dtz.utc)))
        with patch.object(a,'rows',side_effect=rows):a.ews()
        return a.counts

    def test_overdue_ews(self):
        self.assertEqual(self.ews_report(date(2026,11,26))['ews_followup_overdue'],1)

    def test_due_today_not_overdue(self):
        self.assertFalse(self.ews_report(date(2026,11,27)))

    def test_closed_or_unsent_not_overdue(self):
        self.assertFalse(self.ews_report(date(2026,11,1),closed=True))
        self.assertFalse(self.ews_report(date(2026,11,1),state='pending'))

    def test_missing_due_and_review(self):
        result=self.ews_report(None,reviewer=None)
        self.assertEqual(result['ews_due_missing'],1)
        self.assertEqual(result['ews_review_missing'],1)

    def test_insufficient_data_and_invalid_threshold(self):
        a=Audit()
        def rows(label,keys,cb,active=False):
            if label.endswith('EWSRule'):
                cb(self.model(),dict(pk=1,active=True,last_level='insufficient',warning=10,critical=5,direction='high'))
        with patch.object(a,'rows',side_effect=rows):a.ews()
        self.assertEqual(a.counts['ews_data_insufficient'],1)
        self.assertEqual(a.counts['ews_threshold_invalid'],1)

    def test_scope_rejects_invalid(self):
        with self.assertRaises(ValueError):Audit().run('bad')


class InterfaceTests(SimpleTestCase):
    def setUp(self):
        self.rf=RequestFactory()
        self.site=SimpleNamespace(_registry={},each_context=lambda req:{})
        self.report=dict(status='incomplete',as_of='2026-11-27',total_findings=0,counts={},samples=[],coverage=[],
                         sample_limit=100,omitted_samples=0,note='<script>alert(1)</script>')

    def request(self, superuser=True, staff=True, active=True, method='get', path='/'):
        r=getattr(self.rf,method)(path)
        r.user=SimpleNamespace(is_superuser=superuser,is_staff=staff,is_active=active)
        return r

    def test_only_active_staff_superuser(self):
        for flags in [dict(superuser=False),dict(staff=False),dict(active=False)]:
            with self.assertRaises(PermissionDenied):audit_view(self.request(**flags),self.site)

    def test_get_only(self):
        self.assertEqual(audit_view(self.request(method='post'),self.site).status_code,405)

    @patch('risk_quality.views.run_audit')
    def test_json_not_cached(self, mock):
        mock.return_value=self.report
        response=audit_view(self.request(path='/?format=json'),self.site)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response['Cache-Control'],'private, no-store')
        self.assertNotIn(b'ai_api_key',response.content)

    @patch('risk_quality.views.run_audit')
    def test_template_escapes_content(self, mock):
        # Test dashboard escaping independently of site branding/context processors.
        from pathlib import Path
        from django.template import Context, Engine
        mock.return_value=self.report
        response=audit_view(self.request(),self.site)
        engine=Engine(
            dirs=[str(Path(__file__).resolve().parent / 'templates')],
            loaders=[
                ('django.template.loaders.locmem.Loader', {
                    'admin/base_site.html': '{% block content %}{% endblock %}',
                }),
                'django.template.loaders.filesystem.Loader',
            ],
        )
        html=engine.get_template('admin/risk_quality/dashboard.html').render(Context(response.context_data))
        self.assertNotIn('<script>alert(1)</script>',html)
        self.assertIn('&lt;script&gt;',html)

    @patch('risk_quality.management.commands.prisma_risk_audit.run_audit')
    def test_command_json(self, mock):
        mock.return_value=self.report
        out=StringIO();call_command('prisma_risk_audit','--json',stdout=out)
        self.assertIn('incomplete',out.getvalue())

    def test_bad_command_date(self):
        with self.assertRaises(CommandError):call_command('prisma_risk_audit','--as-of','bad')

    def test_bad_sample_limit(self):
        with self.assertRaises(CommandError):call_command('prisma_risk_audit','--sample-limit','501')

    @patch('risk_quality.management.commands.prisma_risk_audit.run_audit')
    def test_failure_flag_for_incomplete(self, mock):
        self.report['coverage']=[dict(status='unsupported')];mock.return_value=self.report
        with self.assertRaises(CommandError):call_command('prisma_risk_audit','--json','--fail-on-findings',stdout=StringIO())
