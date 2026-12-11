import csv
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase, RequestFactory
from django.core.exceptions import PermissionDenied
from .triage import category, summary, safe_csv, worklist_csv, enrich
from .views import audit_view


def report():
    return dict(as_of='2026-11-27',status='needs_review',total_findings=3,counts={
        'required_missing':1,'spin_mapping_review':1,'ews_followup_overdue':1},
        samples=[dict(model='risk.ReAssessmentItem',pk='1',field='existing_control',code='required_missing',message='Review <script>x</script>'),
                 dict(model='risk.ReAssessmentItem',pk='1',field='risk_item',code='spin_mapping_review',message='Map review'),
                 dict(model='risk.EWSAlert',pk='2',field='due_date',code='ews_followup_overdue',message='Action')],
        coverage=[],sample_limit=500,omitted_samples=0,note='Test')


class TriageTests(SimpleTestCase):
    def test_mapping_is_not_data_completion(self):
        self.assertEqual(category('spin_mapping_review'),'mapping')
        self.assertEqual(category('rkap_link_review'),'mapping')
        self.assertEqual(category('owner_missing'),'data')
        self.assertEqual(category('ews_followup_overdue'),'action')

    def test_unknown_codes_remain_visible(self):
        self.assertEqual(category('future_rule'),'data')

    def test_real_audit_totals(self):
        r=report();r['counts']={'kri_definition_incomplete':6,'owner_missing':36,'required_missing':16,'rkap_link_review':15,'spin_mapping_review':376}
        values={g['key']:g['count'] for g in summary(r)}
        self.assertEqual(values,dict(data=58,action=0,mapping=391))

    def test_record_count_deduplicates_multiple_fields(self):
        r=report();r['samples'].append(dict(r['samples'][0],field='penyebab_risiko'))
        self.assertEqual(summary(r)[0]['sample_records'],1)

    def test_csv_formula_protection(self):
        for value in ['=HYPERLINK("x")',' +1','-2','@SUM(1)','\t=1','\r=1']:
            self.assertTrue(safe_csv(value).startswith("'"))
        self.assertEqual(safe_csv('Risiko layanan'),'Risiko layanan')
        self.assertEqual(safe_csv(None),'')

    def test_csv_handles_quotes_and_newlines(self):
        r=report();r['samples'][0]['message']='teks "kutip"\nbaris'
        result=worklist_csv(r,'data',include_context=False)
        rows=list(csv.reader(StringIO(result.lstrip('\ufeff'))))
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[1][8],'teks "kutip"\nbaris')
        self.assertEqual(rows[1][9:13],['','','',''])

    def test_csv_filter_and_original_report_unchanged(self):
        r=report();result=worklist_csv(r,'mapping',include_context=False)
        self.assertIn('spin_mapping_review',result)
        self.assertNotIn('required_missing',result)
        self.assertNotIn('context',r['samples'][0])

    def test_csv_invalid_filter(self):
        with self.assertRaises(ValueError):worklist_csv(report(),'bad',False)

    def test_truncation_disclosed(self):
        r=report();r['omitted_samples']=42
        rows=list(csv.reader(StringIO(worklist_csv(r,'data',False).lstrip('\ufeff'))))
        self.assertEqual(rows[1][-1],'42')

    def test_credentials_not_queried(self):
        rows=[dict(model='risk.AppSetting',pk='1',field='ai_api_key',code='x',message='x')]
        with patch('risk_quality.triage.apps.get_model') as get:
            enrich(rows)
        get.assert_not_called()
        self.assertEqual(rows[0]['current_value'],'')

    @patch('risk_quality.views.run_audit')
    def test_invalid_http_filter(self, audit):
        req=RequestFactory().get('/?category=bad');req.user=SimpleNamespace(is_active=True,is_staff=True,is_superuser=True)
        self.assertEqual(audit_view(req,SimpleNamespace()).status_code,400)
        audit.assert_not_called()

    @patch('risk_quality.views.run_audit')
    @patch('risk_quality.triage.enrich',side_effect=lambda rows:rows)
    def test_http_csv_has_no_cache(self, enrich_mock, audit):
        audit.return_value=report()
        req=RequestFactory().get('/?format=csv&category=data');req.user=SimpleNamespace(is_active=True,is_staff=True,is_superuser=True)
        response=audit_view(req,SimpleNamespace())
        self.assertEqual(response.status_code,200)
        self.assertEqual(response['Cache-Control'],'private, no-store')
        self.assertIn('text/csv',response['Content-Type'])
        self.assertIn(b'required_missing',response.content)
        self.assertNotIn(b'spin_mapping_review',response.content)

    @patch('risk_quality.views.run_audit')
    def test_staff_reader_cannot_export(self,audit):
        req=RequestFactory().get('/?format=csv');req.user=SimpleNamespace(is_active=True,is_staff=True,is_superuser=False)
        with self.assertRaises(PermissionDenied):audit_view(req,SimpleNamespace())
        audit.assert_not_called()
