from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings
from risk.ews_services import EWSError, evaluate_rule, send_approved


@override_settings(PRISMA_LEGACY_EWS_ENABLED=False)
class RAFReleaseGateTests(SimpleTestCase):

    def test_tick_blocked(self):
        with self.assertRaises(CommandError):
            call_command("ews_tick", "--send-approved")

    def test_fx_probe_blocked(self):
        with self.assertRaises(CommandError):
            call_command("ews_fx_tick", "--probe")

    def test_direct_send_blocked_before_db(self):
        with self.assertRaises(EWSError):
            send_approved(1)

    def test_direct_evaluation_blocked_before_db(self):
        with self.assertRaises(EWSError):
            evaluate_rule(1)
