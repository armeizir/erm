from decimal import Decimal
from types import SimpleNamespace
from django.test import SimpleTestCase
from .kri_inline_advice import threshold_check

interval = threshold_check.__globals__["interval"]


class ThresholdIntervalTests(SimpleTestCase):

    def test_inclusive_lower(self):
        self.assertEqual(
            interval("≥ 85% dan < 95%"),
            (Decimal("85"), True, Decimal("95"), False, "%")
        )

    def test_inclusive_upper(self):
        self.assertEqual(
            interval("> 5% dan ≤ 15%"),
            (Decimal("5"), False, Decimal("15"), True, "%")
        )

    def test_decimal_comma(self):
        self.assertEqual(
            interval("≥ 0,85 dan < 0,95"),
            (Decimal("0.85"), True, Decimal("0.95"), False, None)
        )

    def test_invalid_intervals(self):
        self.assertIsNone(interval("≥ 95% dan < 85%"))
        self.assertIsNone(interval("≥ 85% dan < 95"))
        self.assertIsNone(interval("> 5% dan < 5%"))

    def test_backward_compatibility(self):
        self.assertEqual(
            interval("85–95%"),
            (Decimal("85"), True, Decimal("95"), True, "%")
        )
        self.assertEqual(
            interval("85% - < 95%"),
            (Decimal("85"), True, Decimal("95"), False, "%")
        )

    def test_quality_validation(self):
        for green, yellow, red in [
            ("≥ 95%", "≥ 85% dan < 95%", "< 85%"),
            ("≤ 5%", "> 5% dan ≤ 15%", "> 15%"),
        ]:
            row = SimpleNamespace(
                green=green,
                yellow=yellow,
                red=red,
                source_notes={"target_unit": "%"}
            )
            self.assertEqual(threshold_check(row)[0], "pass")
