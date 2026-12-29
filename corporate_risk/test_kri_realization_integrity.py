from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from . import kri_monitoring as m
from .kri_monitoring_core import value_status
from .kri_ews_core import mapped_level


class RealizationIntegrityTests(SimpleTestCase):

    def setUp(self):
        self.config = {
            "rules": [">=85%", "80-<85%", "<80%"],
            "unit": "%",
            "low": "0",
            "high": "100",
            "mode": "continuous",
            "frequency": "monthly",
        }

        self.setup = SimpleNamespace(
            config=self.config,
            start_date=date(2027, 1, 1),
            grace_days=5,
        )

        self.real = SimpleNamespace(
            period_start=date(2027, 1, 1),
            period_end=date(2027, 1, 31),
            deadline=date(2027, 2, 5),
            value="85",
            status="Aman",
            evidence_ref="Laporan Januari",
            evidence_pdf=b"",
            evidence_hash="",
            note="",
        )

    def validate(self):
        with patch.object(
            m.timezone,
            "localdate",
            return_value=date(2027, 2, 6),
        ):
            m.validate_realization_integrity(
                self.setup, self.real
            )

    def test_valid_realization(self):
        self.validate()

    def test_status_tampering(self):
        self.real.status = "Bahaya"
        with self.assertRaises(ValidationError):
            self.validate()

    def test_deadline_tampering(self):
        self.real.deadline = date(2027, 2, 10)
        with self.assertRaises(ValidationError):
            self.validate()

    def test_period_tampering(self):
        self.real.period_end = date(2027, 1, 30)
        with self.assertRaises(ValidationError):
            self.validate()

    def test_evidence_hash_tampering(self):
        self.real.evidence_hash = "invalid"
        with self.assertRaises(ValidationError):
            self.validate()

    def test_invalid_pdf(self):
        with self.assertRaises(ValidationError):
            m.validate_realization_pdf(b"%PDF-fake")

    def test_critical_note_required(self):
        self.real.value = "79"
        self.real.status = "Bahaya"
        with self.assertRaises(ValidationError):
            self.validate()

    def test_missing_evidence_reference(self):
        self.real.evidence_ref = ""
        with self.assertRaises(ValidationError):
            self.validate()

    def test_monitoring_and_ews_boundaries(self):
        for value, status, level in [
            ("100", "Aman", "normal"),
            ("85", "Aman", "normal"),
            ("84.99", "Hati-hati", "watch"),
            ("80", "Hati-hati", "watch"),
            ("79.99", "Bahaya", "critical"),
            ("0", "Bahaya", "critical"),
        ]:
            with self.subTest(value=value):
                self.assertEqual(
                    value_status(self.config, value)[1], status
                )
                self.assertEqual(
                    mapped_level(self.config, value), level
                )

    def test_reject_out_of_domain(self):
        with self.assertRaises(ValueError):
            value_status(self.config, "101")
