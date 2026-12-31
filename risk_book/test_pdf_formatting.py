from django.test import SimpleTestCase
from risk_book.book_export import pdf_narrative


class PdfFormattingTests(SimpleTestCase):

    def test_default_justify(self):
        rows = pdf_narrative("<p>Narasi risiko.</p>")
        self.assertEqual(rows[0][0], "justify")

    def test_explicit_alignment(self):
        rows = pdf_narrative(
            '<p style="text-align:center">Judul</p>'
        )
        self.assertEqual(rows[0][0], "center")

    def test_list_count_and_reset(self):
        html = (
            "<ol>"
            + "".join(
                f"<li>Internal {i}</li>"
                for i in range(1, 16)
            )
            + "</ol><ol>"
            + "".join(
                f"<li>Eksternal {i}</li>"
                for i in range(1, 17)
            )
            + "</ol>"
        )

        rows = pdf_narrative(html)

        self.assertEqual(len(rows), 31)
        self.assertEqual(rows[0][3], "1.")
        self.assertEqual(rows[14][3], "15.")
        self.assertEqual(rows[15][3], "1.")
        self.assertEqual(rows[-1][3], "16.")

    def test_nested_list(self):
        rows = pdf_narrative(
            "<ol><li>Utama<ul>"
            "<li>Turunan</li></ul></li>"
            "<li>Kedua</li></ol>"
        )

        self.assertEqual(
            [(r[2], r[3]) for r in rows],
            [(1, "1."), (2, "•"), (1, "2.")]
        )

    def test_heading(self):
        rows = pdf_narrative(
            "<p><strong>A. Konteks Internal</strong></p>"
        )

        self.assertTrue(rows[0][4])
        self.assertEqual(rows[0][0], "left")

    def test_paragraph_inside_list(self):
        rows = pdf_narrative(
            "<ol><li><p>Kalimat pertama</p>"
            "<p>Kalimat lanjutan</p></li></ol>"
        )

        self.assertEqual(rows[0][3], "1.")
        self.assertIsNone(rows[1][3])
        self.assertEqual(rows[1][2], 1)
