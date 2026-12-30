from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .inherent_assessment import (
    assessment_hash,
    build_justification_rows,
    level_label,
)
from .inherent_style import palette, valid_color
from .profile_blocks import fingerprint
from . import test_profile_blocks as fixtures


class InherentAssessmentTests(SimpleTestCase):

    def risk(self):
        cell = SimpleNamespace(
            pk=1,
            skor=25,
            level_risiko=SimpleNamespace(nama="High"),
            level_risiko_id=5,
            skala_probabilitas=SimpleNamespace(nama="Hampir Selalu Terjadi"),
            skala_probabilitas_id=5,
            skala_dampak=SimpleNamespace(nama="Sangat Tinggi"),
            skala_dampak_id=5,
            warna_hex="#FF0000",
            aktif=True,
        )

        return SimpleNamespace(
            pk=1,
            summary_id=1,
            no_risiko=1,
            peristiwa_risiko="Contoh risiko",
            kemungkinan=5,
            dampak=5,
            level_risiko=25,
            matrix_cell_inheren=cell,
        )

    def test_source_level(self):
        self.assertEqual(level_label(self.risk()), "High (25)")

    def test_inconsistent_score(self):
        risk = self.risk()
        risk.level_risiko = 17
        self.assertIn("verifikasi", level_label(risk))

    def test_missing_matrix(self):
        risk = self.risk()
        risk.matrix_cell_inheren = None
        self.assertEqual(level_label(risk), "Belum dilengkapi")

    def test_inactive_matrix(self):
        risk = self.risk()
        risk.matrix_cell_inheren.aktif = False
        self.assertIn("tidak aktif", level_label(risk))

    @patch(
        "risk_book.inherent_assessment.InherentRiskJustification.objects.filter",
        return_value=[]
    )
    def test_missing_justification(self, adapter):
        rows = build_justification_rows([self.risk()])
        self.assertEqual(len(rows[0]), 4)
        self.assertEqual(rows[1][2], "Belum dilengkapi")

    @patch(
        "risk_book.inherent_assessment.InherentRiskJustification.objects.filter"
    )
    def test_stale_justification(self, adapter):
        risk = self.risk()

        note = SimpleNamespace(
            risk_id=risk.pk,
            assessment_hash=assessment_hash(risk),
            likelihood="Dasar kemungkinan",
            impact="Dasar dampak",
            reference="Referensi uji",
        )

        adapter.return_value = [note]

        rows = build_justification_rows([risk])
        self.assertEqual(rows[1][2], "Dasar kemungkinan")

        risk.kemungkinan = 4

        rows = build_justification_rows([risk])
        self.assertIn("review ulang", rows[1][2])

    def test_color_sanitization_and_scope(self):
        self.assertEqual(valid_color("FF0000"), "#FF0000")
        self.assertEqual(valid_color("red;display:none"), "")

        meta = {"row_colors": ["#FF0000"]}

        self.assertEqual(
            palette("inherent_justification",meta,1,1)[0],
            "#FF0000"
        )

        self.assertIsNone(
            palette("inherent_justification",meta,1,2)
        )

        self.assertIsNone(palette("inherent",meta,1,1))

    def test_color_is_part_of_fingerprint(self):
        profile = SimpleNamespace(
            pk=1,
            judul="Uji",
            tahun=2027,
        )

        rows = [["Risiko","Level"],["R1","High"]]

        a = fingerprint(profile,"inherent_justification",rows,{
            "row_colors":["#FF0000"]
        })

        b = fingerprint(profile,"inherent_justification",rows,{
            "row_colors":["#FFFF00"]
        })

        self.assertNotEqual(a,b)


class InherentSnapshotTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        fixtures.ProfileSnapshotTests.setUpTestData.__func__(cls)
        cls.section = cls.book.sections.get(code="2.2.2")

    @patch("risk_book.profile_admin.snapshot_details")
    @patch("risk_book.profile_admin.build_rows")
    def test_frozen_color_and_exports(self, adapter, metadata):
        from io import BytesIO
        from zipfile import ZipFile
        from .book_preview import prepare_book
        from .book_export import pdf_export,docx_export

        rows = [
            ["Identifikasi Risiko","Level Risiko",
             "Justifikasi Kemungkinan","Justifikasi Dampak"],
            ["Risk #1 — Uji","High (25)","Dasar uji","Dampak uji"],
        ]

        style = {
            "row_colors":["#FF0000"],
            "assessment_hashes":["a"*64],
        }

        adapter.return_value = rows
        metadata.return_value = style

        self.client.force_login(self.user)

        url = reverse(
            fixtures.risk_admin_site.name+":risk_book_block_source",
            args=[self.book.pk,self.section.pk,"inherent_justification"],
        )

        preview = self.client.get(url)
        self.assertEqual(preview.status_code,200)
        self.assertContains(preview,"#FF0000")

        rev = fingerprint(
            self.profile,"inherent_justification",rows,style
        )

        response = self.client.post(url,{
            "confirm":"yes",
            "fingerprint":rev,
        })

        self.assertEqual(response.status_code,302)

        block = self.section.blocks.get()

        # Regression: builder must render the inserted snapshot.
        builder=self.client.get(
            f"/admin/risk_book/riskprofilebook/{self.book.pk}/builder/",
            {"section":self.section.pk},
        )

        self.assertEqual(builder.status_code,200)
        self.assertContains(builder,"#FF0000")
        self.assertContains(builder,"High (25)")


        self.assertEqual(
            block.source_meta["row_colors"],
            ["#FF0000"]
        )

        # Perubahan sumber tidak mengubah snapshot historis.
        metadata.return_value = {
            **style,"row_colors":["#FFFF00"]
        }

        changed = self.client.get(url)

        self.assertContains(changed,"Data PRISMA telah berubah")

        block.refresh_from_db()

        self.assertEqual(
            block.source_meta["row_colors"],
            ["#FF0000"]
        )

        data = prepare_book(self.book,lambda *a:"")

        pdf,_ = pdf_export(self.book,data)
        self.assertTrue(pdf.startswith(b"%PDF"))

        docx = docx_export(self.book,data)

        with ZipFile(BytesIO(docx)) as z:
            xml = z.read("word/document.xml")

        self.assertIn(b'FF0000',xml)
        self.assertIn(b'AE0000',xml)


class InherentTemplateFallbackTests(SimpleTestCase):

    def test_missing_source_meta(self):
        from django.template.loader import render_to_string

        html=render_to_string(
            "admin/risk_book/source_visual.html",
            {
                "source_key":"inherent_justification",
                "source_rows":[
                    ["Risiko","Level","Kemungkinan","Dampak"],
                    ["Risk #1","High (25)","Uji","Uji"],
                ],
            },
        )

        self.assertIn("High (25)",html)
