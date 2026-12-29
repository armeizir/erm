from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase

from . import kri_workflow as wf


class BAReadinessTests(SimpleTestCase):

    def setUp(self):
        self.rows = [
            SimpleNamespace(pk=1),
            SimpleNamespace(pk=2),
        ]

    def check(self, approval=None, valid=False,
              pending=False, excluded=()):

        with (
            patch.object(wf.take, "group_rows",
                         return_value=self.rows),
            patch.object(wf.take, "unresolved",
                         return_value=pending),
            patch.object(wf.take, "excluded",
                         side_effect=lambda r: r.pk in excluded),
            patch.object(wf.take, "approval",
                         return_value=(approval, valid)),
        ):
            return wf.ba_weight_error(self.rows[0])

    def test_pending_takeout(self):
        self.assertIn(
            "Take Out", self.check(pending=True)
        )

    def test_no_approval(self):
        self.assertIn(
            "belum disetujui", self.check()
        )

    def test_stale_approval(self):
        self.assertIn(
            "tidak lagi valid",
            self.check(SimpleNamespace(weights={}))
        )

    def test_valid_approval(self):
        self.assertEqual(
            self.check(
                SimpleNamespace(weights={"1": "50", "2": "50"}),
                True
            ), ""
        )

    def test_invalid_total(self):
        self.assertIn(
            "100%",
            self.check(
                SimpleNamespace(weights={"1": "50", "2": "49"}),
                True
            )
        )

    def test_invalid_membership(self):
        self.assertIn(
            "Cakupan",
            self.check(
                SimpleNamespace(weights={"1": "50", "3": "50"}),
                True
            )
        )

    def test_invalid_weight(self):
        self.assertIn(
            "tidak valid",
            self.check(
                SimpleNamespace(weights={"1": "NaN", "2": "100"}),
                True
            )
        )

    def test_approved_takeout_excluded(self):
        self.assertEqual(
            self.check(
                SimpleNamespace(weights={"1": "100"}),
                True,
                excluded=(2,)
            ), ""
        )
