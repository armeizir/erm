"""SPIN coverage, compatibility, admin and import regression tests."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook, load_workbook
from icofr.models import RCMSet, RCMImportBatch, RCMRisk, RCMControl, RCMEntry
from icofr.services.importer import validate_batch, import_batch, parse_workbook
from icofr.services.exporter import build_rcm_export
from icofr.forms import RCMUploadForm


def workbook_bytes():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Jenis", "Transaction Level Control (TLC)"])
    sheet.append(["Versi", "SPIN-TEST"])
    sheet.append(["Entitas", "No Sub Proses", "Deskripsi Sub Proses", "Ref. Risiko", "Ref. Kontrol"])
    sheet.append(["PLN Batam", "OP-01", "Pemeliharaan pembangkit", "R-01", "C-01"])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


class SPINCoverageTests(TestCase):
    def test_legacy_creation_remains_icofr(self):
        rcm = RCMSet.objects.create(rcm_type="TLC", version="legacy")
        self.assertTrue(rcm.scope_icofr)
        self.assertFalse(rcm.scope_operations)
        self.assertFalse(rcm.scope_compliance)

    def test_shared_rcm_can_cover_multiple_objectives(self):
        rcm = RCMSet(rcm_type="TLC", version="shared", scope_operations=True,
                     scope_compliance=True, scope_icofr=True)
        rcm.full_clean()
        rcm.save()
        self.assertEqual(RCMSet.objects.count(), 1)
        self.assertEqual(rcm.scope_display, "Operasional; Kepatuhan; ICOFR")

    def test_empty_scope_rejected_by_model_and_database(self):
        rcm = RCMSet(rcm_type="TLC", version="invalid", scope_icofr=False)
        with self.assertRaises(ValidationError):
            rcm.full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            rcm.save()

    def test_upload_requires_scope(self):
        form = RCMUploadForm(data={}, files={"file": SimpleUploadedFile("rcm.xlsx", workbook_bytes())})
        self.assertFalse(form.is_valid())
        self.assertIn("cakupan SPIN", str(form.errors))

    def test_nonfinancial_import_keeps_scope_and_is_not_in_icofr(self):
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            batch = RCMImportBatch(scope_operations=True, scope_compliance=True, scope_icofr=False,
                                   original_filename="operations.xlsx")
            batch.upload.save("operations.xlsx", ContentFile(workbook_bytes()), save=True)
            validate_batch(batch)
            self.assertEqual(batch.status, RCMImportBatch.Status.VALIDATED)
            rcm = import_batch(batch)
            self.assertTrue(rcm.scope_operations)
            self.assertTrue(rcm.scope_compliance)
            self.assertFalse(rcm.scope_icofr)
            self.assertEqual(rcm.entries.count(), 1)
            self.assertFalse(RCMSet.objects.filter(scope_icofr=True).exists())
            with self.assertRaises(ValueError):
                import_batch(batch)
            self.assertEqual(RCMSet.objects.count(), 1)

    def test_icofr_import_still_requires_financial_headers(self):
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            batch = RCMImportBatch(original_filename="financial.xlsx")
            batch.upload.save("financial.xlsx", ContentFile(workbook_bytes()), save=True)
            validate_batch(batch)
            self.assertEqual(batch.status, RCMImportBatch.Status.FAILED)
            self.assertIn("account_description", str(batch.validation_errors))
            self.assertIn("assertions_raw", str(batch.validation_errors))

    def test_export_retains_scope_metadata_and_can_be_parsed(self):
        rcm = RCMSet.objects.create(rcm_type="TLC", version="export", scope_operations=True, scope_icofr=False)
        risk = RCMRisk.objects.create(rcm_set=rcm, reference="R-01")
        control = RCMControl.objects.create(rcm_set=rcm, reference="C-01")
        RCMEntry.objects.create(rcm_set=rcm, risk=risk, control=control, source_row_number=1)
        data = build_rcm_export(rcm)
        workbook = load_workbook(BytesIO(data))
        self.assertEqual(workbook.active["B4"].value, "Operasional")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "rcm.xlsx"
            path.write_bytes(data)
            self.assertFalse(parse_workbook(path, financial_reporting=False).errors)


class SPINAdminTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser("spin-admin", "spin@example.com", "x")
        self.client.force_login(self.user)

    def test_icofr_filter_includes_shared_and_excludes_nonfinancial(self):
        RCMSet.objects.create(rcm_type="TLC", version="OPERATIONS-ONLY", scope_operations=True, scope_icofr=False)
        RCMSet.objects.create(rcm_type="TLC", version="SHARED-ICOFR", scope_operations=True)
        response = self.client.get(reverse("risk_admin:icofr_rcmset_changelist"), {"scope_icofr__exact": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "SHARED-ICOFR")
        self.assertNotContains(response, "OPERATIONS-ONLY")

    def test_manual_new_rcm_defaults_to_operational(self):
        response = self.client.get(reverse("risk_admin:icofr_rcmset_add"))
        self.assertEqual(response.status_code, 200)
        form = response.context["adminform"].form
        self.assertTrue(form.initial["scope_operations"])
        self.assertFalse(form.initial["scope_icofr"])

    def test_final_rcm_scope_cannot_be_changed_in_admin(self):
        rcm = RCMSet.objects.create(rcm_type="TLC", version="locked", status="FINAL")
        self.client.post(reverse("risk_admin:icofr_rcmset_change", args=[rcm.pk]), {
            "version": "locked", "rcm_type": "TLC", "scope_operations": "on", "_save": "Save",
        })
        rcm.refresh_from_db()
        self.assertTrue(rcm.scope_icofr)
        self.assertFalse(rcm.scope_operations)

    def test_manual_entry_exposes_row_number(self):
        response = self.client.get(reverse("risk_admin:icofr_rcmentry_add"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("source_row_number", response.context["adminform"].form.fields)
