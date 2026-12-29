from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from . import kri_ews as ews


class EWSRealizationIntegrityTests(SimpleTestCase):

    def setUp(self):
        config = {
            "rules": [">=85%", "80-<85%", "<80%"],
            "unit": "%",
            "low": "0",
            "high": "100",
            "mode": "continuous",
            "frequency": "monthly",
        }

        self.setup = SimpleNamespace(
            kri_id=1,
            kri=SimpleNamespace(code="TEST-01"),
            agreement_id=1,
            subject_hash="test-subject",
            config=config,
            start_date=date(2027, 1, 1),
            grace_days=5,
        )

        self.rule = SimpleNamespace(
            kri_activation="test-activation",
            kri_setup=self.setup,
            max_age_days=366,
        )

        self.real = SimpleNamespace(
            pk=1,
            period_start=date(2027, 1, 1),
            period_end=date(2027, 1, 31),
            deadline=date(2027, 2, 5),
            value="78",
            status="Bahaya",
            state="verified",
            reviewed_by_id=2,
            submitted_by_id=3,
            reviewed_at=datetime(
                2027, 2, 5, tzinfo=timezone.utc
            ),
            attempt=1,
            evidence_ref="Test evidence",
            evidence_pdf=b"",
            evidence_hash="",
            note="Test tindak lanjut",
        )

    def source(self):
        with patch.object(
            ews, "validate_binding"
        ), patch.object(
            ews.Real.objects, "filter"
        ) as query:

            query.return_value.defer.return_value \
                .order_by.return_value.first.return_value = self.real

            return ews.source_data(
                self.rule, date(2027, 2, 6)
            )

    def test_valid_critical_realization(self):
        result = self.source()
        self.assertEqual(result["level"], "critical")
        self.assertEqual(result["value"], "78")

    def test_submitted_not_consumed(self):
        self.real.state = "submitted"
        self.assertIsNone(self.source()["value"])

    def test_self_review_not_consumed(self):
        self.real.reviewed_by_id = self.real.submitted_by_id
        self.assertIsNone(self.source()["value"])

    def test_invalid_deadline_not_consumed(self):
        self.real.deadline = date(2027, 2, 20)
        self.assertIsNone(self.source()["value"])

    def test_invalid_checksum_not_consumed(self):
        self.real.evidence_hash = "invalid"
        self.assertIsNone(self.source()["value"])

    def test_inconsistent_status_not_consumed(self):
        self.real.status = "Aman"
        self.assertIsNone(self.source()["value"])

    def test_missing_critical_note_not_consumed(self):
        self.real.note = ""
        self.assertIsNone(self.source()["value"])
