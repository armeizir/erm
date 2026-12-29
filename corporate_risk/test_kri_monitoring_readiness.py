from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from . import kri_monitoring as m


class MonitoringWeightGateTests(SimpleTestCase):

    def setUp(self):
        self.row = SimpleNamespace(
            pk=11,
            risk=SimpleNamespace(summary_id=4),
        )

        self.approval = SimpleNamespace(
            pk=5,
            signature="approved-version",
            weights={"11": "4.25"},
        )

        self.item = {
            "weight_approval_id": 5,
            "weight_approval_signature": "approved-version",
            "weight_pct": "4.25",
        }

    def check_gate(self, item, valid=True, error="", profile=4):
        with patch(
            "corporate_risk.kri_profile_scope.selected_profile",
            return_value=SimpleNamespace(pk=profile),
        ), patch.object(
            m.wf, "ba_weight_error", return_value=error
        ), patch.object(
            m.take, "approval",
            return_value=(self.approval, valid),
        ):
            return m.ba_monitor_weight_error(self.row, item)

    def test_valid_weight(self):
        self.assertEqual(self.check_gate(self.item), "")

    def test_missing_approval(self):
        self.assertTrue(self.check_gate(self.item, valid=False))

    def test_changed_signature(self):
        item = dict(self.item, weight_approval_signature="changed")
        self.assertTrue(self.check_gate(item))

    def test_changed_weight(self):
        item = dict(self.item, weight_pct="9.99")
        self.assertTrue(self.check_gate(item))

    def test_nonfinite_weight(self):
        item = dict(self.item, weight_pct="NaN")
        self.assertTrue(self.check_gate(item))

    def test_takeout_or_weight_blocker(self):
        self.assertTrue(self.check_gate(
            self.item, error="Take Out belum selesai"
        ))

    def test_missing_current_provenance(self):
        self.assertTrue(self.check_gate({"weight_pct": "4.25"}))

    def test_historical_compatibility(self):
        self.assertEqual(self.check_gate(
            {"weight_pct": "4.25"}, profile=5
        ), "")
