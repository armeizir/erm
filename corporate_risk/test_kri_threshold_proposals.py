from django.test import SimpleTestCase
from .kri_threshold_proposals import propose


class ThresholdProposalTests(SimpleTestCase):

    def test_higher_better(self):
        p = propose("≥ 95%", "85–95%", "< 85%")
        self.assertEqual(p["yellow"], "≥ 85% dan < 95%")

    def test_lower_better(self):
        p = propose("≤ 5%", "5–15%", "> 15%")
        self.assertEqual(p["yellow"], "> 5% dan ≤ 15%")

    def test_decimal_comma(self):
        p = propose("≥ 0,95", "0,85–0,95", "< 0,85")
        self.assertEqual(p["yellow"], "≥ 0.85 dan < 0.95")

    def test_complex_overlap(self):
        self.assertIsNone(
            propose("≤ 1%", "1–2,5%", "≤ 2,5%")
        )

    def test_identical_categories(self):
        self.assertIsNone(propose("≥ 1", "0", "0"))

    def test_mixed_units(self):
        self.assertIsNone(
            propose("≥ 95%", "85–95", "< 85")
        )

    def test_gap(self):
        self.assertIsNone(
            propose("≥ 100%", "95–99%", "< 95%")
        )
