from datetime import date, datetime, time
from unittest.mock import patch
from django.test import TestCase
from django.core.exceptions import ValidationError
from django.core.management import call_command

from .models import AwarenessCampaign, AwarenessEmailSchedule, AwarenessEmailDelivery
from .scheduler import tick
from .scheduler_core import WIB


class AwarenessSchedulerTests(TestCase):
    def setUp(self):
        self.campaign = AwarenessCampaign.objects.create(title="Scheduler test",
            start_date=date(2026, 12, 20), end_date=date(2026, 12, 31), is_active=True)
        self.schedule = AwarenessEmailSchedule.objects.create(campaign=self.campaign,
            recipient="example@example.com", enabled=True, frequency="weekly", weekdays="0,3",
            start_date=date(2026, 12, 21), end_date=date(2026, 12, 31), send_time=time(8))
        self.now = datetime(2026, 12, 21, 8, 5, tzinfo=WIB)
        self.base_url = "https://example.com"

    def test_dry_run_no_reservation_or_mail(self):
        with patch("awareness.scheduler.send_awareness_notification") as send:
            self.assertEqual(list(tick(now=self.now)), [(self.campaign.pk, "DRY_RUN_DUE")])
            send.assert_not_called()
        self.assertEqual(AwarenessEmailDelivery.objects.count(), 0)

    def test_send_once_and_reserve_before_send(self):
        def fake(*args, **kwargs):
            self.assertEqual(AwarenessEmailDelivery.objects.get().status, "processing")
            return 1
        with patch("awareness.scheduler.send_awareness_notification", side_effect=fake) as send:
            self.assertEqual(list(tick(send=True, now=self.now, base_url=self.base_url))[0][1], "ACCEPTED")
            self.assertEqual(list(tick(send=True, now=self.now, base_url=self.base_url))[0][1], "SKIPPED_ALREADY_RESERVED")
            send.assert_called_once_with(self.campaign, ["example@example.com"], base_url=self.base_url)
        self.assertEqual(AwarenessEmailDelivery.objects.get().status, "accepted")

    def test_exception_not_retried(self):
        with patch("awareness.scheduler.send_awareness_notification", side_effect=OSError("private")) as send:
            self.assertEqual(list(tick(send=True, now=self.now, base_url=self.base_url))[0][1], "UNCONFIRMED")
            list(tick(send=True, now=self.now, base_url=self.base_url))
            send.assert_called_once()
        self.assertNotIn("private", AwarenessEmailDelivery.objects.get().detail)

    def test_no_send_when_closed_or_disabled(self):
        self.campaign.is_active = False
        self.campaign.save()
        with patch("awareness.scheduler.send_awareness_notification") as send:
            self.assertEqual(list(tick(send=True, now=self.now, base_url=self.base_url)), [])
            send.assert_not_called()

    def test_invalid_campaign_period_and_weekdays(self):
        self.schedule.end_date = date(2027, 1, 1)
        self.schedule.weekdays = ""
        with self.assertRaises(ValidationError):
            self.schedule.full_clean()

    def test_command_defaults_to_dry_run(self):
        with patch("awareness.scheduler.send_awareness_notification") as send:
            call_command("awareness_scheduler_tick")
            send.assert_not_called()
        self.assertFalse(AwarenessEmailDelivery.objects.exists())

    def test_explicit_https_url_required(self):
        with self.assertRaises(ValueError):
            list(tick(send=True, now=self.now))
        self.assertFalse(AwarenessEmailDelivery.objects.exists())


    def test_model_form_accepts_and_records_days(self):
        from .scheduler_admin import ScheduleForm
        form = ScheduleForm(data={"recipient": "example@example.com", "enabled": "on",
            "frequency": "weekly", "weekdays": ["0", "3"], "start_date": "2026-12-21",
            "end_date": "2026-12-31", "send_time": "08:00"}, instance=self.schedule)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().weekdays, "0,3")

    def test_backend_zero_not_retried(self):
        with patch("awareness.scheduler.send_awareness_notification", return_value=0) as send:
            self.assertEqual(list(tick(send=True, now=self.now, base_url=self.base_url))[0][1], "UNCONFIRMED")
            list(tick(send=True, now=self.now, base_url=self.base_url))
            send.assert_called_once()
