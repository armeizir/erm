from datetime import timedelta
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase,TestCase
from django.utils import timezone
from . import test_ews as original
from .ews_models import EWSRule,EWSAlert
from .ews_services import source_data,evaluate_rule,snapshot_for,review_alert,send_approved,digest
from .ews_fx_models import EWSFXPosition,EWSFXQuote,EWSFXFeed,EWSFXAIDraft
from .ews_fx_feed import parse_jisdor,FXFeedError,URL
from .ews_fx_ai import validate_ai,FXAIError,generate_fx_draft

class FXParserTests(SimpleTestCase):
    def xml(self,rate='16000',currency='USD',day=None):
        return ('<DataSet><NewDataSet><Table><tgl_subkursasing>'+str(day or timezone.localdate())+
            '</tgl_subkursasing><jual_subkursasing>'+rate+'</jual_subkursasing><mts_subkursasing>'+currency+
            '</mts_subkursasing></Table></NewDataSet></DataSet>').encode()
    def test_bi_dataset_schema(self):
        day,rate,key=parse_jisdor(self.xml(),timezone.localdate())
        self.assertEqual(day,timezone.localdate());self.assertEqual(rate,16000);self.assertEqual(len(key),64)
    def test_schema_and_html_fail_closed(self):
        for raw in (b'<html>Blocked</html>',b'<root><rate>16000</rate></root>',b'invalid'):
            with self.assertRaises(FXFeedError):parse_jisdor(raw,timezone.localdate())
    def test_bad_rates(self):
        for rate in ('NaN','Infinity','0','-1','16,000'):
            with self.assertRaises(FXFeedError):parse_jisdor(self.xml(rate=rate),timezone.localdate())
    def test_future_quote(self):
        with self.assertRaises(FXFeedError):parse_jisdor(self.xml(day=timezone.localdate()+timedelta(days=1)),timezone.localdate())
    def test_non_usd_rejected(self):
        with self.assertRaises(FXFeedError):parse_jisdor(self.xml(currency='SGD'),timezone.localdate())
    def test_dtd_and_size_rejected(self):
        for raw in (b'<!DOCTYPE a><a/>',b'x'*(1024*1024+1)):
            with self.assertRaises(FXFeedError):parse_jisdor(raw,timezone.localdate())
    def test_ambiguous_latest(self):
        raw=b'<root>'+self.xml()+self.xml(rate='17000')+b'</root>'
        with self.assertRaises(FXFeedError):parse_jisdor(raw,timezone.localdate())
    def test_ai_validation(self):
        self.assertIn('Validasi',validate_ai('{"analysis":"Posisi perlu dievaluasi.","actions":["Validasi kewajiban."]}'))
        for raw in ('{}','{"analysis":"Kerugian Rp100","actions":["Uji"]}',
                    '{"analysis":"<b>teks</b>","actions":["Uji"]}'):
            with self.assertRaises(FXAIError):validate_ai(raw)

    def test_probe_is_read_only_without_config(self):
        out=StringIO()
        with patch('risk.management.commands.ews_fx_tick.fetch_jisdor',return_value=(timezone.localdate(),Decimal(16000),'a'*64)):
            call_command('ews_fx_tick',probe=True,stdout=out)
        self.assertIn('PROBE BI:',out.getvalue())
    def test_gemini_transport_uses_runtime_key_and_bounded_json(self):
        from .ews_fx_ai import _request_gemini
        from unittest.mock import MagicMock
        import json
        cfg=SimpleNamespace(ai_model='test-model',ai_base_url='',ai_temperature=Decimal('.2'),runtime_ai_api_key='dummy-test-only')
        response=MagicMock();response.__enter__.return_value.read.return_value=json.dumps({'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{}'}]}}]}).encode()
        opener=MagicMock();opener.open.return_value=response
        with patch('risk.ews_fx_ai.request.build_opener',return_value=opener):
            self.assertEqual(_request_gemini(cfg,'Test'),'{}')
        self.assertNotIn('dummy-test-only',opener.open.call_args.args[0].full_url)
        self.assertEqual(opener.open.call_args.args[0].get_header('X-goog-api-key'),'dummy-test-only')

class FXWorkflowTests(TestCase):
    def setUp(self):
        original.EWSTests.setUp(self)
        EWSRule.objects.filter(pk=self.rule.pk).update(source='fx_deviation',metric=None,
            value_unit='%',warning=5,critical=10,direction='high',max_age_days=30)
        self.rule.refresh_from_db()
        self.position=EWSFXPosition.objects.create(rule=self.rule,budget_rate=15000,
            uncovered_payables=100000,uncovered_receivables=0,as_of=self.today,
            horizon_end=self.today+timedelta(days=30),note='Posisi neto pada horizon yang sama.')
        self.quote=EWSFXQuote.objects.create(date=self.today,rate=16000,source_url=URL,raw_digest='x'*64)
        EWSFXFeed.objects.create(name='jisdor',quote=self.quote,healthy=True,last_attempt=timezone.now())
    def data(self):return source_data(self.rule,self.today)
    def approve(self):
        alert=evaluate_rule(self.rule.pk)
        return review_alert(alert.pk,self.pair,'approve',expected_fingerprint=alert.fingerprint)
    def deliver(self,alert):return original.EWSTests.deliver(self,alert)
    def test_payable_sensitivity(self):
        d=self.data();self.assertAlmostEqual(Decimal(d['value']),Decimal('6.6666666667'),places=8)
        self.assertEqual(Decimal(d['estimated_impact_rp']),100000000)
        self.assertEqual(evaluate_rule(self.rule.pk).level,'watch')
    def test_impact_source(self):
        self.rule.source='fx_impact';self.rule.value_unit='Rp'
        self.assertEqual(Decimal(self.data()['value']),100000000)
    def test_receivable_adverse_depreciation_is_not_assumed(self):
        self.position.uncovered_payables=0;self.position.uncovered_receivables=100000;self.position.save()
        self.assertEqual(Decimal(self.data()['value']),0)
    def test_receivable_adverse_appreciation(self):
        self.position.uncovered_payables=0;self.position.uncovered_receivables=100000;self.position.save()
        EWSFXQuote.objects.filter(pk=self.quote.pk).update(rate=14000)
        self.assertEqual(Decimal(self.data()['estimated_impact_rp']),100000000)
    def test_net_zero(self):
        self.position.uncovered_receivables=100000;self.position.save()
        self.assertEqual(Decimal(self.data()['value']),0);self.assertIsNone(evaluate_rule(self.rule.pk))
    def test_unconfigured_position_is_insufficient(self):
        self.position.delete();self.assertIsNone(self.data()['value'])
    def test_stale_quote(self):
        EWSFXQuote.objects.filter(pk=self.quote.pk).update(date=self.today-timedelta(days=6))
        self.assertIsNone(self.data()['value'])
    def test_failed_feed(self):
        EWSFXFeed.objects.update(healthy=False);self.assertIsNone(self.data()['value'])
    def test_stopped_scheduler(self):
        EWSFXFeed.objects.update(last_attempt=timezone.now()-timedelta(days=2))
        self.assertIsNone(self.data()['value'])
    def test_expired_horizon(self):
        EWSFXPosition.objects.filter(pk=self.position.pk).update(horizon_end=self.today-timedelta(days=1))
        self.assertIsNone(self.data()['value'])
    def test_old_position(self):
        EWSFXPosition.objects.filter(pk=self.position.pk).update(as_of=self.today-timedelta(days=31))
        self.assertIsNone(self.data()['value'])
    def test_invalid_units_fail_closed(self):
        self.rule.value_unit='USD';self.assertIsNone(self.data()['value'])
    def test_pending_never_sends(self):
        alert=evaluate_rule(self.rule.pk)
        with patch('risk.ews_services.smtp_connection') as smtp:
            self.assertFalse(send_approved(alert.pk));smtp.assert_not_called()
    def test_review_delivery_once(self):
        alert=self.approve();self.assertTrue(self.deliver(alert));self.assertFalse(self.deliver(alert))
        self.assertIn('Posisi neto USD:',mail.outbox[-1].body)
    def test_changed_quote_invalidates_approval(self):
        alert=self.approve();EWSFXQuote.objects.filter(pk=self.quote.pk).update(rate=17000)
        self.assertFalse(self.deliver(alert))
    def test_changed_position_invalidates_approval(self):
        alert=self.approve();EWSFXPosition.objects.filter(pk=self.position.pk).update(uncovered_payables=200000)
        self.assertFalse(self.deliver(alert))
    def test_failed_feed_blocks_approved(self):
        alert=self.approve();EWSFXFeed.objects.update(healthy=False)
        self.assertFalse(self.deliver(alert))
    def test_repeated_source_does_not_create_duplicates(self):
        first=evaluate_rule(self.rule.pk)
        EWSFXFeed.objects.update(last_attempt=timezone.now())
        self.assertEqual(evaluate_rule(self.rule.pk).pk,first.pk)
    def test_worker_dry_run_no_writes_or_ai_or_email(self):
        with patch('risk.management.commands.ews_fx_tick.fetch_jisdor',return_value=(self.today,Decimal(16000),'y'*64)),patch('risk.ews_services.EmailMessage') as email:
            before=EWSAlert.objects.count()
            call_command('ews_fx_tick',dry_run=True,with_ai=True,stdout=StringIO())
            self.assertEqual(EWSAlert.objects.count(),before);self.assertEqual(EWSFXQuote.objects.count(),1)
            self.assertFalse(EWSFXAIDraft.objects.exists());email.assert_not_called()
    def test_worker_failure_marks_data_insufficient(self):
        with patch('risk.management.commands.ews_fx_tick.fetch_jisdor',side_effect=FXFeedError('Gagal')):
            with self.assertRaises(CommandError):call_command('ews_fx_tick',stdout=StringIO())
        self.assertEqual(evaluate_rule(self.rule.pk).level,'insufficient')
    def test_no_active_rule_skips_network(self):
        EWSRule.objects.filter(pk=self.rule.pk).update(active=False)
        with patch('risk.management.commands.ews_fx_tick.fetch_jisdor') as fetch:
            call_command('ews_fx_tick',stdout=StringIO());fetch.assert_not_called()
    def test_ai_disabled_no_request(self):
        self.assertFalse(generate_fx_draft(self.rule))
    def test_stale_ai_draft_not_included(self):
        self.position.ai_enabled=True;self.position.save()
        EWSFXAIDraft.objects.create(rule=self.rule,base_digest='wrong',text='OLD DRAFT',model='test')
        self.assertNotIn('OLD DRAFT',snapshot_for(self.rule)['body'])
    def test_ai_generation_and_changed_data_review(self):
        self.position.ai_enabled=True;self.position.save()
        cfg=SimpleNamespace(ai_aktif=True,ai_provider='gemini',ai_api_key='not-a-real-key',ai_base_url='',ai_model='test-model')
        with patch('risk.models.AppSetting.get_solo',return_value=cfg),patch('risk.ews_fx_ai._request_gemini',return_value='{"analysis":"Periksa sensitivitas posisi.","actions":["Validasi jadwal arus kas."]}') as api:
            self.assertTrue(generate_fx_draft(self.rule));self.assertFalse(generate_fx_draft(self.rule));self.assertEqual(api.call_count,1)
        alert=self.approve();self.assertIn('Periksa sensitivitas posisi',alert.snapshot['body'])
        EWSFXAIDraft.objects.filter(rule=self.rule).update(text='Draf berubah')
        self.assertFalse(self.deliver(alert))

    def test_worker_delivery_is_scoped_to_fx_and_approval(self):
        alert=self.approve()
        with patch('risk.ews_services.smtp_connection',return_value=(mail.get_connection('django.core.mail.backends.locmem.EmailBackend'),'ews@example.com')):
            call_command('ews_fx_tick',send_only=True,stdout=StringIO())
            call_command('ews_fx_tick',send_only=True,stdout=StringIO())
        self.assertEqual(len(mail.outbox),1)
    def test_ai_failure_does_not_send_or_invent_narrative(self):
        self.position.ai_enabled=True;self.position.save()
        cfg=SimpleNamespace(ai_aktif=True,ai_provider='gemini',ai_api_key='test-only',ai_base_url='',ai_model='test-model')
        with patch('risk.models.AppSetting.get_solo',return_value=cfg),patch('risk.ews_fx_ai._request_gemini',side_effect=TimeoutError),patch('risk.ews_services.EmailMessage') as email:
            with self.assertRaises(FXAIError):generate_fx_draft(self.rule)
            self.assertFalse(EWSFXAIDraft.objects.exists());email.assert_not_called()
    def test_pending_send_worker_never_sends(self):
        evaluate_rule(self.rule.pk)
        with patch('risk.ews_services.EmailMessage') as email:
            call_command('ews_fx_tick',send_only=True,stdout=StringIO());email.assert_not_called()
