from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from awareness.models import AwarenessCampaign


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SendTestMailTests(TestCase):
    def test_send_test_get_confirms_post_sends(self):
        admin = get_user_model().objects.create_superuser(
            "admin", "admin@example.invalid", "secret"
        )
        today = timezone.localdate()
        campaign = AwarenessCampaign.objects.create(
            title="Camp",
            topic="manajemen_risiko",
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            passing_score=70,
            max_attempts=1,
            is_active=True,
            notification_test_email="default@example.invalid",
        )
        url = reverse("risk_admin:awareness_campaign_send_test", args=[campaign.pk])
        client = Client(enforce_csrf_checks=True)
        client.force_login(admin)

        response = client.get(url, {"email": "victim@example.invalid"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="default@example.invalid"')
        self.assertNotContains(response, "victim@example.invalid")
        self.assertEqual(len(mail.outbox), 0)

        self.assertEqual(client.post(url, {"email": "to@example.invalid"}).status_code, 403)
        self.assertEqual(len(mail.outbox), 0)

        token = client.cookies["csrftoken"].value
        response = client.post(
            url, {"email": "to@example.invalid", "csrfmiddlewaretoken": token}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["to@example.invalid"])
