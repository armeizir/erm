from django.test import SimpleTestCase
from corporate_risk import kri_monitoring_core as monitor

parse_rule = monitor.simulate.__globals__["parse_rule"]
SimError = monitor.simulate.__globals__["SimError"]


class MonitoringIntervalTests(SimpleTestCase):

    def check_samples(self, rules, samples):
        config = {
            "rules": rules,
            "unit": "%",
            "low": "0",
            "high": "100",
            "mode": "continuous",
        }

        monitor.validate_threshold(rules, "%", "0", "100", "continuous")

        for raw, expected in samples:
            self.assertEqual(
                monitor.value_status(config, raw)[1], expected
            )

    def test_higher_is_better(self):
        self.check_samples(
            ["≥ 95%", "≥ 85% dan < 95%", "< 85%"],
            [
                ("84.99", "Bahaya"),
                ("85", "Hati-hati"),
                ("94.99", "Hati-hati"),
                ("95", "Aman"),
                ("100", "Aman"),
            ]
        )

    def test_lower_is_better(self):
        self.check_samples(
            ["≤ 5%", "> 5% dan ≤ 15%", "> 15%"],
            [
                ("5", "Aman"),
                ("5.01", "Hati-hati"),
                ("15", "Hati-hati"),
                ("15.01", "Bahaya"),
            ]
        )

    def test_backward_compatibility(self):
        self.check_samples(
            ["≥ 95%", "85% sampai < 95%", "< 85%"],
            [("85", "Hati-hati"), ("95", "Aman")]
        )

    def test_wrong_unit(self):
        with self.assertRaises(SimError):
            parse_rule("≥ 85% dan < 95%", "MW")

    def test_invalid_range(self):
        with self.assertRaises(SimError):
            parse_rule("≥ 95% dan < 85%", "%")

    def test_missing_unit(self):
        with self.assertRaises(SimError):
            parse_rule("≥ 0.85 dan < 0.95", "")
