from types import SimpleNamespace
from django.test import SimpleTestCase

from .kri_weight_scenarios import (
    approval_status,
    valid_approved_weights,
    source_summary,
)


class WeightGovernanceTests(SimpleTestCase):

    def setUp(self):
        self.rows = [
            SimpleNamespace(pk=1),
            SimpleNamespace(pk=2),
        ]
        self.source = {"invalid": 0, "balanced": True}

    def test_pending(self):
        self.assertEqual(approval_status(
            1, None, False, False, self.source
        )[0], "pending")

    def test_unapproved(self):
        self.assertEqual(approval_status(
            0, None, False, False, self.source
        )[0], "ready")

    def test_stale(self):
        self.assertEqual(approval_status(
            0, object(), False, True, self.source
        )[0], "stale")

    def test_invalid(self):
        self.assertEqual(approval_status(
            0, object(), True, False, self.source
        )[0], "invalid")

    def test_approved(self):
        self.assertEqual(approval_status(
            0, object(), True, True, self.source
        )[0], "approved")

    def test_incomplete(self):
        self.assertEqual(approval_status(
            0, None, False, False,
            {"invalid": 1, "balanced": False}
        )[0], "incomplete")

    def test_normalize(self):
        self.assertEqual(approval_status(
            0, None, False, False,
            {"invalid": 0, "balanced": False}
        )[0], "normalize")

    def test_valid_weights(self):
        self.assertTrue(valid_approved_weights(
            {"1": "49.99", "2": "50.01"}, self.rows
        ))

        for weights in (
            {"1": "50", "2": "49"},
            {"1": "100"},
            {"1": "-1", "2": "101"},
            {"1": "NaN", "2": "100"},
            {"1": "50", "3": "50"},
        ):
            self.assertFalse(
                valid_approved_weights(weights, self.rows)
            )

    def test_source_tolerance(self):
        self.assertTrue(source_summary(
            self.rows, lambda r: "49.9999999999"
        )["balanced"])

    def test_incomplete_total(self):
        self.assertFalse(source_summary(
            self.rows,
            lambda r: "100" if r.pk == 1 else None
        )["balanced"])
