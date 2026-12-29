from django.test import SimpleTestCase
from corporate_risk.kri_progress_views import summarize


class KRIProgressTests(SimpleTestCase):

    def item(self, **kwargs):
        result = dict(
            excluded=False,
            verified=False,
            state="Draft",
            quality="block",
            takeout="none",
            ba=False,
            evidence=False,
        )
        result.update(kwargs)
        return result

    def test_takeout_excluded_from_denominator(self):
        rows = [
            self.item(verified=True, state="Verified", quality="ready"),
            self.item(takeout="pending"),
            self.item(excluded=True, takeout="approved"),
        ]
        result = summarize(rows)
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["active"], 2)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(result["progress"], 50)
        self.assertEqual(result["takeout_pending"], 1)

    def test_historical_evidence_not_verification(self):
        result = summarize([
            self.item(ba=True, evidence=True)
        ])
        self.assertEqual(result["evidence"], 1)
        self.assertEqual(result["verified"], 0)

    def test_empty_scope(self):
        self.assertIsNone(summarize([])["progress"])
