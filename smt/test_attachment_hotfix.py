import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from masterdata.models import OrganizationUnit
from .models import Document, Attachment
from .storage import PrivateDocumentStorage


class SecureAttachmentRenderingTests(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            "attachment_hotfix_admin",
            "attachment@example.test",
            "test-password",
        )
        self.unit = OrganizationUnit.objects.create(
            code="SMT-ATT-FIX",
            name="SMT Attachment Hotfix",
        )
        self.client.force_login(self.user)

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        field = Attachment._meta.get_field("berkas")
        storage = PrivateDocumentStorage()
        storage._location = temp.name

        storage_patch = patch.object(field, "storage", storage)
        storage_patch.start()
        self.addCleanup(storage_patch.stop)

    def create_document(self, kind, status="draft"):
        doc = Document.objects.create(
            jenis=kind,
            nomor=f"{kind}-ATT-{status}",
            judul="Secure Attachment Regression",
            unit_pemilik=self.unit,
            status=status,
            tanggal_berlaku=timezone.localdate(),
        )
        attachment = Attachment.objects.create(
            document=doc,
            nama="Lampiran Uji",
            jenis="lain",
            berkas=SimpleUploadedFile(
                "test.pdf",
                b"%PDF-1.4\nattachment regression test",
                content_type="application/pdf",
            ),
        )
        model = (
            "prosedurintegrasi"
            if kind == "PI"
            else "instruksikerja"
        )
        change_url = reverse(
            f"risk_admin:smt_{model}_change",
            args=[doc.pk],
        )
        download_url = reverse(
            f"risk_admin:smt_{model}_download",
            args=[doc.pk, attachment.pk],
        )
        return doc, attachment, change_url, download_url

    def test_locked_pi_and_ik_render_without_storage_url(self):
        for kind in ("PI", "IK"):
            with self.subTest(kind=kind):
                doc, attachment, url, download = (
                    self.create_document(kind)
                )

                with patch(
                    "smt.electronic_approval.locked",
                    return_value=True,
                ):
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, download)
                    self.assertNotContains(
                        response, 'type="file"'
                    )

                    rejected = self.client.post(
                        url, {"_save": "Save"}
                    )
                    self.assertEqual(rejected.status_code, 403)

                self.assertTrue(
                    Attachment.objects.filter(
                        pk=attachment.pk
                    ).exists()
                )

    def test_draft_pi_and_ik_remain_editable(self):
        for kind in ("PI", "IK"):
            with self.subTest(kind=kind):
                doc, attachment, url, download = (
                    self.create_document(kind)
                )
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, download)

    def test_active_and_retired_documents_render(self):
        for kind in ("PI", "IK"):
            for status in ("active", "retired"):
                with self.subTest(kind=kind, status=status):
                    doc, attachment, url, download = (
                        self.create_document(kind, status)
                    )
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, download)

    def test_authenticated_download_and_private_storage(self):
        doc, attachment, url, download = (
            self.create_document("PI")
        )

        response = self.client.get(download)
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            b"attachment regression test",
            b"".join(response.streaming_content),
        )
        response.close()

        with self.assertRaises(ValueError):
            _ = attachment.berkas.url

        unauthorized = get_user_model().objects.create_user(
            username="attachment_no_permission",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(unauthorized)

        self.assertEqual(
            self.client.get(download).status_code, 403
        )

        self.client.logout()
        self.assertEqual(
            self.client.get(download).status_code, 302
        )
