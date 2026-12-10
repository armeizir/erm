from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group,Permission
from django.contrib.admin.sites import AdminSite
from django.core import mail
from django.core.exceptions import PermissionDenied,ValidationError
from django.core.management import call_command
from django.test import TestCase,RequestFactory,override_settings
from django.utils import timezone
from corporate_risk.models import RiskMetric,MonteCarloMetricHistory,MultiMetricMonteCarloResult
from masterdata.models import MasterBUMN,TahunBuku,PeriodeLaporan
from risk.models import ProfilRisikoKorporatSummary,ProfilRisikoKorporatItem,PenugasanUnitBisnis,RiskForecastResult
from risk.ews_models import EWSRule,EWSAlert,EWSEvent
from risk.ews_services import classify,evaluate_rule,review_alert,send_approved,update_followup,source_data,EWSError
from risk.ews_admin import EWSAlertAdmin,visible_alerts

class EWSTests(TestCase):
    def setUp(self):
        self.today=timezone.localdate()
        User=get_user_model()
        self.pair=User.objects.create_user(username='ews-pair',email='pair@example.com',is_staff=True)
        self.pic=User.objects.create_user(username='ews-pic',email='pic@example.com',is_staff=True)
        self.other=User.objects.create_user(username='ews-other',is_staff=True)
        self.superuser=User.objects.create_superuser(username='ews-admin',email='admin@example.com',password='test-only')
        permissions=Permission.objects.filter(content_type__app_label='risk',codename__in=['view_ewsalert','change_ewsalert'])
        for u in (self.pair,self.pic,self.other): u.user_permissions.add(*permissions)
        self.group=Group.objects.create(name='EWS BID MRK')
        self.assignment=PenugasanUnitBisnis.objects.create(user=self.pair,unit_bisnis=self.group,peran='PAIRING_OFFICER',aktif=True)
        bumn=MasterBUMN.objects.create(nama='PLN Batam EWS',kode='EWS')
        summary=ProfilRisikoKorporatSummary.objects.create(judul='EWS Test',tahun=self.today.year)
        self.risk=ProfilRisikoKorporatItem.objects.create(summary=summary,no_item=1,bumn=bumn,sasaran_korporat='Keandalan',peristiwa_risiko='Gangguan')
        self.metric=RiskMetric.objects.create(corporate_risk_item=self.risk,name='Kejadian',unit='kejadian',is_active=True)
        year=TahunBuku.objects.create(tahun=self.today.year)
        self.period=PeriodeLaporan.objects.create(tahun_buku=year,kode_periode='EWS',nama_periode='EWS',jenis_periode='bulanan',tanggal_mulai=self.today.replace(day=1),tanggal_selesai=self.today)
        self.history=MonteCarloMetricHistory.objects.create(metric=self.metric,periode=self.period,tanggal_data=self.today,metric_value=12,status='verified')
        self.rule=EWSRule.objects.create(name='Peringatan gangguan',risk=self.risk,metric=self.metric,unit=self.group,pic=self.pic,
            source='actual',direction='high',warning=10,critical=20,value_unit='kejadian',recommendation='Periksa penyebab gangguan.',active=True)
    def alert(self): return evaluate_rule(self.rule.pk)
    def approve(self,alert=None):
        alert=alert or self.alert()
        return review_alert(alert.pk,self.pair,'approve',expected_fingerprint=alert.fingerprint)
    def deliver(self,alert):
        with patch('risk.ews_services.smtp_connection',return_value=(mail.get_connection('django.core.mail.backends.locmem.EmailBackend'),'ews@example.com')):
            return send_approved(alert.pk)
    def test_inclusive_high_and_low_thresholds(self):
        for value,expected in [(0,'normal'),(10,'watch'),(20,'critical')]: self.assertEqual(classify(value,10,20,'high'),expected)
        for value,expected in [(30,'normal'),(20,'watch'),(10,'critical')]: self.assertEqual(classify(value,20,10,'low'),expected)
    def test_detect_never_sends(self):
        with patch('risk.ews_services.EmailMessage') as send:
            alert=self.alert();self.assertEqual(alert.state,'pending');send.assert_not_called()
    def test_duplicate_evaluation_is_idempotent(self):
        self.assertEqual(self.alert().pk,self.alert().pk);self.assertEqual(EWSAlert.objects.count(),1)
    def test_normal_does_not_create_alert(self):
        MonteCarloMetricHistory.objects.filter(pk=self.history.pk).update(metric_value=0)
        self.assertIsNone(self.alert());self.rule.refresh_from_db();self.assertEqual(self.rule.last_level,'normal')
    def test_no_data_is_not_normal(self):
        MonteCarloMetricHistory.objects.all().delete()
        self.assertEqual(self.alert().level,'insufficient')
    def test_stale_data_is_insufficient(self):
        MonteCarloMetricHistory.objects.filter(pk=self.history.pk).update(tanggal_data=self.today-timedelta(days=46))
        self.assertEqual(self.alert().level,'insufficient')
    def test_unverified_latest_blocks_old_verified(self):
        MonteCarloMetricHistory.objects.filter(pk=self.history.pk).update(tanggal_data=self.today-timedelta(days=1))
        other_period=PeriodeLaporan.objects.create(tahun_buku=self.period.tahun_buku,kode_periode='EWS2',nama_periode='EWS2',jenis_periode='bulanan',tanggal_mulai=self.today,tanggal_selesai=self.today)
        MonteCarloMetricHistory.objects.create(metric=self.metric,periode=other_period,tanggal_data=self.today,metric_value=1,status='updated')
        self.assertEqual(self.alert().level,'insufficient')
    def test_future_only_is_insufficient(self):
        MonteCarloMetricHistory.objects.filter(pk=self.history.pk).update(tanggal_data=self.today+timedelta(days=1))
        self.assertEqual(self.alert().level,'insufficient')
    def test_other_pairing_and_superuser_cannot_approve(self):
        alert=self.alert()
        for user in (self.other,self.superuser,self.pic):
            with self.assertRaises(PermissionDenied): review_alert(alert.pk,user,'approve',expected_fingerprint=alert.fingerprint)
    def test_approval_does_not_send(self):
        with patch('risk.ews_services.EmailMessage') as send:
            alert=self.approve();self.assertEqual(alert.state,'approved');send.assert_not_called()
    def test_pending_never_sends(self):
        alert=self.alert()
        with patch('risk.ews_services.smtp_connection') as connection:
            self.assertFalse(send_approved(alert.pk));connection.assert_not_called()
    def test_approved_delivery_once(self):
        alert=self.approve()
        self.assertTrue(self.deliver(alert));self.assertFalse(self.deliver(alert))
        alert.refresh_from_db();self.assertEqual(alert.state,'sent');self.assertIsNotNone(alert.due_date)
        self.assertEqual(mail.outbox[-1].to,['pic@example.com'])
        self.assertEqual(mail.outbox[-1].body,alert.snapshot['body'])
    def test_changed_data_invalidates_approval(self):
        alert=self.approve()
        MonteCarloMetricHistory.objects.filter(pk=self.history.pk).update(metric_value=21)
        self.assertFalse(self.deliver(alert));alert.refresh_from_db();self.assertEqual(alert.state,'superseded')
    def test_changed_email_invalidates_approval(self):
        alert=self.approve();self.pic.email='new@example.com';self.pic.save()
        self.assertFalse(self.deliver(alert))
    def test_changed_pairing_invalidates_approval(self):
        alert=self.approve();self.assignment.aktif=False;self.assignment.save()
        self.assertFalse(self.deliver(alert))
    def test_removed_permission_invalidates_approval(self):
        alert=self.approve();self.pair.user_permissions.clear()
        self.assertFalse(self.deliver(alert))
    def test_disabled_rule_blocks_delivery(self):
        alert=self.approve();EWSRule.objects.filter(pk=self.rule.pk).update(active=False)
        self.assertFalse(self.deliver(alert))
    def test_smtp_failure_is_not_retried(self):
        alert=self.approve()
        with patch('risk.ews_services.smtp_connection',return_value=(None,'ews@example.com')),patch('risk.ews_services.EmailMessage') as message:
            message.return_value.send.side_effect=TimeoutError
            self.assertFalse(send_approved(alert.pk));self.assertFalse(send_approved(alert.pk))
            self.assertEqual(message.return_value.send.call_count,1)
        alert.refresh_from_db();self.assertEqual(alert.state,'uncertain')
    def test_missing_smtp_does_not_claim_message(self):
        alert=self.approve()
        with patch('risk.ews_services.smtp_connection',side_effect=EWSError('SMTP belum aktif')):
            with self.assertRaises(EWSError): send_approved(alert.pk)
        alert.refresh_from_db();self.assertEqual(alert.state,'approved')
    def test_reject_requires_reason(self):
        alert=self.alert()
        with self.assertRaises(EWSError): review_alert(alert.pk,self.pair,'reject',expected_fingerprint=alert.fingerprint)
    def test_rejected_alert_not_recreated_same_data(self):
        alert=self.alert();review_alert(alert.pk,self.pair,'reject','Tidak relevan',alert.fingerprint)
        self.assertEqual(self.alert().state,'rejected')
    def test_revision_and_resubmit_audited(self):
        alert=self.alert();review_alert(alert.pk,self.pair,'revision','Klarifikasi',alert.fingerprint)
        review_alert(alert.pk,self.pair,'resubmit','Sudah diperiksa',alert.fingerprint)
        alert.refresh_from_db();self.assertEqual(alert.state,'pending')
        self.assertTrue(alert.events.filter(action='resubmit').exists())
    def test_stale_review_page_blocked(self):
        alert=self.alert()
        with self.assertRaises(EWSError): review_alert(alert.pk,self.pair,'approve',expected_fingerprint='wrong')
    def test_new_data_supersedes_pending(self):
        alert=self.alert();MonteCarloMetricHistory.objects.filter(pk=self.history.pk).update(metric_value=22)
        new=self.alert();alert.refresh_from_db()
        self.assertEqual(alert.state,'superseded');self.assertEqual(new.level,'critical')
    def test_recovery_does_not_close_sent_followup(self):
        alert=self.approve();self.deliver(alert)
        MonteCarloMetricHistory.objects.filter(pk=self.history.pk).update(metric_value=0)
        self.alert();alert.refresh_from_db();self.assertEqual(alert.followup_state,'open');self.assertEqual(alert.state,'sent')
    def test_pic_can_submit_but_not_close(self):
        alert=self.approve();self.deliver(alert)
        update_followup(alert.pk,self.pic,'Sudah diperbaiki','https://example.com/evidence','submitted')
        with self.assertRaises(PermissionDenied): update_followup(alert.pk,self.pic,'Tutup','','closed')
        update_followup(alert.pk,self.pair,'Diperiksa','','closed')
        alert.refresh_from_db();self.assertEqual(alert.followup_state,'closed')
    def test_other_user_cannot_followup(self):
        alert=self.approve();self.deliver(alert)
        with self.assertRaises(PermissionDenied): update_followup(alert.pk,self.other,'Catatan','','working')
    def test_evidence_requires_https(self):
        alert=self.approve();self.deliver(alert)
        with self.assertRaises(EWSError): update_followup(alert.pk,self.pic,'Catatan','http://example.com','working')
    def test_unrelated_user_cannot_see_alert(self):
        alert=self.alert();self.assertFalse(visible_alerts(self.other).filter(pk=alert.pk).exists())
        self.assertTrue(visible_alerts(self.pair).filter(pk=alert.pk).exists())
        self.assertTrue(visible_alerts(self.pic).filter(pk=alert.pk).exists())
    def test_get_review_has_no_side_effect(self):
        alert=self.alert();factory=RequestFactory();request=factory.get('/review/');request.user=self.pair
        site=AdminSite(name='test_ews');model_admin=EWSAlertAdmin(EWSAlert,site)
        count=EWSEvent.objects.count();response=model_admin.review_view(request,alert.pk)
        self.assertEqual(response.status_code,200);self.assertEqual(EWSEvent.objects.count(),count)
    def test_dry_run_does_not_write_or_send(self):
        with patch('risk.ews_services.EmailMessage') as message:
            call_command('ews_tick',dry_run=True,stdout=StringIO())
            self.assertFalse(EWSAlert.objects.exists());message.assert_not_called()
    def test_tick_without_flag_never_sends(self):
        alert=self.approve()
        with patch('risk.ews_services.EmailMessage') as message:
            call_command('ews_tick',stdout=StringIO());message.assert_not_called()
        alert.refresh_from_db();self.assertEqual(alert.state,'approved')
    def test_signal_evaluates_on_commit_without_email(self):
        with patch('risk.ews_services.EmailMessage') as message:
            with self.captureOnCommitCallbacks(execute=True):
                self.history.metric_value=22;self.history.save()
            self.assertTrue(EWSAlert.objects.filter(level='critical').exists());message.assert_not_called()
    def test_invalid_thresholds_rejected(self):
        self.rule.critical=5
        with self.assertRaises(ValidationError): self.rule.full_clean()
    def test_missing_pairing_blocks_active_rule_validation(self):
        PenugasanUnitBisnis.objects.filter(pk=self.assignment.pk).update(aktif=False)
        with self.assertRaises(ValidationError): self.rule.full_clean()
    def test_forecast_scenario_and_horizon(self):
        self.rule.source='forecast';self.rule.scenario='baseline';self.rule.confidence='P50'
        RiskForecastResult.objects.create(risk_metric=self.metric,forecast_date=self.today,period_start=self.today,
            period_end=self.today+timedelta(days=30),forecast_value=30,scenario_type='pessimistic',confidence_level='P50')
        self.assertIsNone(source_data(self.rule,self.today)['value'])
        row=RiskForecastResult.objects.create(risk_metric=self.metric,forecast_date=self.today,period_start=self.today,
            period_end=self.today+timedelta(days=30),forecast_value=12,scenario_type='baseline',confidence_level='P50')
        self.assertEqual(Decimal(source_data(self.rule,self.today)['value']),12)
        row.period_end=self.today-timedelta(days=1);row.save()
        self.assertIsNone(source_data(self.rule,self.today)['value'])
    def test_monte_carlo_probability_adapter(self):
        result=MultiMetricMonteCarloResult.objects.create(corporate_risk_item=self.risk,forecast_periode=self.period,probability_not_achieve_target=75)
        self.rule.source='probability';self.rule.metric=None;self.rule.value_unit='%';self.rule.warning=50;self.rule.critical=70
        self.assertEqual(Decimal(source_data(self.rule,self.today)['value']),75)
    def test_csrf_review_template_contains_token(self):
        from django.template.loader import get_template
        self.assertIn('csrf_token',get_template('admin/risk/ewsalert/review.html').template.source)

# Dedicated HTTP surface: permissions and CSRF are tested independently of the project's URL layout.
from django.urls import path,reverse
from risk.ews_admin import register_ews
http_site=AdminSite(name='ews_tests')
register_ews(http_site)
from riskproject.admin_site import risk_admin_site as prisma_admin_site
urlpatterns=[
    path('ews-test-admin/',http_site.urls),
    path('prisma-admin/',prisma_admin_site.urls),
]

@override_settings(ROOT_URLCONF='risk.test_ews',ALLOWED_HOSTS=['testserver'])
class EWSHTTPTests(TestCase):
    setUp = EWSTests.setUp
    alert = EWSTests.alert
    # Inherit fixtures only, not a second copy of the workflow tests.
    def test_http_post_requires_csrf(self):
        from django.test import Client
        alert=self.alert();client=Client(enforce_csrf_checks=True);client.force_login(self.pair)
        url=reverse('ews_tests:risk_ewsalert_review',args=[alert.pk])
        response=client.post(url,{'action':'approve','fingerprint':alert.fingerprint})
        self.assertEqual(response.status_code,403)
        alert.refresh_from_db();self.assertEqual(alert.state,'pending')
    def test_http_pairing_approval_queues_without_mail(self):
        alert=self.alert();self.client.force_login(self.pair)
        with patch('risk.ews_services.EmailMessage') as message:
            response=self.client.post(reverse('ews_tests:risk_ewsalert_review',args=[alert.pk]),{'action':'approve','fingerprint':alert.fingerprint})
            self.assertEqual(response.status_code,302);message.assert_not_called()
        alert.refresh_from_db();self.assertEqual(alert.state,'approved')
    def test_http_other_unit_denied(self):
        alert=self.alert();self.client.force_login(self.other)
        response=self.client.get(reverse('ews_tests:risk_ewsalert_review',args=[alert.pk]))
        self.assertEqual(response.status_code,404)
    def test_http_pic_cannot_approve(self):
        alert=self.alert();self.client.force_login(self.pic)
        response=self.client.post(reverse('ews_tests:risk_ewsalert_review',args=[alert.pk]),{'action':'approve','fingerprint':alert.fingerprint})
        self.assertEqual(response.status_code,403)
    def test_http_email_preview_escapes_markup(self):
        EWSRule.objects.filter(pk=self.rule.pk).update(recommendation='<script>alert(1)</script>')
        alert=self.alert();self.client.force_login(self.pair)
        response=self.client.get(reverse('ews_tests:risk_ewsalert_review',args=[alert.pk]))
        self.assertEqual(response.status_code,200)
        self.assertNotContains(response,'<script>alert(1)</script>')
        self.assertContains(response,'&lt;script&gt;alert(1)&lt;/script&gt;')
    def test_http_plain_admin_post_cannot_set_approved(self):
        alert=self.alert();self.client.force_login(self.pair)
        self.client.post(reverse('ews_tests:risk_ewsalert_change',args=[alert.pk]),{'state':'approved','_save':'Save'})
        alert.refresh_from_db();self.assertEqual(alert.state,'pending')
